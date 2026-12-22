"""Shared stdlib-only primitives for public HTML data providers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.parse
import urllib.request

UA = "MidwayAdvisor/0.5-dev"

_SKIP_TAGS = frozenset({"style", "script", "noscript", "svg"})
_BLOCK_START_TAGS = frozenset({"li", "tr", "h1", "h2", "h3", "h4", "br", "p"})
_BLOCK_END_TAGS = frozenset({"li", "tr", "h1", "h2", "h3", "h4", "p"})

_MONTHS_SHORT = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_MONTHS_FULL = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

_MS_DATE_RE = re.compile(
    r"^([A-Za-z]{3})\s+(\d{1,2}),\s+(\d{4}),\s+(\d{1,2}):(\d{2})\s+(AM|PM)\s+UTC$",
    re.IGNORECASE,
)
_DP_DATE_RE = re.compile(r"^(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})$")
_PATCH_RE = re.compile(r"\bPatch[:\s]+([0-9]+\.[0-9]+[a-z]?)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ProviderMeta:
    """Provenance metadata recorded for each parsed provider hero record."""

    source: str
    parser_version: str
    sample_definition: str
    page_date: str
    patch: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        data: dict[str, str | None] = {
            "source": self.source,
            "parser_version": self.parser_version,
            "sample_definition": self.sample_definition,
            "page_date": self.page_date,
        }
        if self.patch is not None:
            data["patch"] = self.patch
        return data


class Visible(HTMLParser):
    """Extract visible plain text from HTML, skipping script/style/noscript/svg."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self.skip += 1
        if tag in _BLOCK_START_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
        if tag in _BLOCK_END_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data + " ")

    def result(self) -> str:
        return "\n".join(
            " ".join(line.split())
            for line in "".join(self.parts).splitlines()
            if line.strip()
        )


def clean(html: str) -> str:
    """Convert raw HTML into normalized visible lines."""
    parser = Visible()
    parser.feed(html)
    parser.close()
    return parser.result()


def extract_field(regex: str, text: str, *, field_name: str | None = None) -> str:
    """Extract the first regex capture group or raise a descriptive ValueError."""
    match = re.search(regex, text, re.I)
    if not match:
        raise ValueError(f"页面缺字段 {field_name or regex}")
    return match.group(1)


def val(regex: str, text: str) -> str:
    """Backward-compatible alias for extract_field."""
    return extract_field(regex, text)


def extract_block(text: str, start: str, end: str) -> str:
    """Extract text strictly between start and end markers, raising ValueError if missing."""
    if start not in text:
        raise ValueError(f"页面缺少区块起点: {start}")
    after = text.split(start, 1)[1]
    if end not in after:
        raise ValueError(f"页面缺少区块终点: {end} (在 {start} 之后)")
    return after.split(end, 1)[0].strip()


def block(text: str, start: str, end: str) -> str:
    """Backward-compatible alias for extract_block."""
    return extract_block(text, start, end)


def nonempty_lines(text: str) -> list[str]:
    """Return stripped non-empty lines from text."""
    return [line.strip() for line in text.splitlines() if line.strip()]


def lines(text: str) -> list[str]:
    """Backward-compatible alias for nonempty_lines."""
    return nonempty_lines(text)


def extract_patch(text: str) -> str | None:
    """Extract optional game patch tag (e.g. '7.38c') if present in page text."""
    match = _PATCH_RE.search(text)
    return match.group(1) if match else None


def parse_provider_date(source: str, date_str: str) -> datetime:
    """Parse provider date string into timezone-aware UTC datetime without C-locale dependency."""
    if not isinstance(date_str, str) or not date_str.strip():
        raise ValueError(f"日期为空 ({source}): {date_str!r}")
    normalized = " ".join(date_str.strip().split())
    src = source.strip().lower()

    if src in ("ms", "midwaystats"):
        match = _MS_DATE_RE.match(normalized)
        if not match:
            raise ValueError(f"MidwayStats 日期格式无效: {date_str!r}")
        mon_s, day_s, year_s, hour_s, minute_s, ampm = match.groups()
        month = _MONTHS_SHORT.get(mon_s.lower())
        if month is None:
            raise ValueError(f"MidwayStats 月份无效: {date_str!r}")
        hour12 = int(hour_s)
        minute = int(minute_s)
        if not (1 <= hour12 <= 12) or not (0 <= minute <= 59):
            raise ValueError(f"MidwayStats 时间无效: {date_str!r}")
        if ampm.upper() == "AM":
            hour24 = 0 if hour12 == 12 else hour12
        else:
            hour24 = 12 if hour12 == 12 else hour12 + 12
        return datetime(int(year_s), month, int(day_s), hour24, minute, tzinfo=timezone.utc)

    if src in ("dp", "dotacounterpick"):
        match = _DP_DATE_RE.match(normalized)
        if not match:
            raise ValueError(f"DotaCounterPick 日期格式无效: {date_str!r}")
        day_s, mon_s, year_s = match.groups()
        month = _MONTHS_FULL.get(mon_s.lower())
        if month is None:
            raise ValueError(f"DotaCounterPick 月份无效: {date_str!r}")
        return datetime(int(year_s), month, int(day_s), tzinfo=timezone.utc)

    raise ValueError(f"未知数据来源: {source!r}")


def atomic_write_json(path: Path, data: object) -> None:
    """Atomically write JSON with flush+fsync+os.replace and temp cleanup on failure."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    replaced = False
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent,
            delete=False,
            mode="w",
            encoding="utf8",
            prefix=f".{target.name}.",
            suffix=".tmp",
        ) as f:
            tmp_path = Path(f.name)
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
        replaced = True
    finally:
        if not replaced and tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def fetch_html(
    url: str,
    *,
    ua: str = UA,
    timeout: int = 10,
    max_bytes: int = 4_000_000,
) -> str:
    """Fetch public HTML enforcing same-host and blocking HTTPS->HTTP downgrade."""
    req_parts = urllib.parse.urlsplit(url)
    request = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        final_parts = urllib.parse.urlsplit(response.geturl())
        if final_parts.scheme.lower() not in ("http", "https"):
            raise ValueError(f"不支持的协议: {final_parts.scheme}")
        if req_parts.scheme.lower() == "https" and final_parts.scheme.lower() != "https":
            raise ValueError(f"禁止协议降级: {req_parts.scheme} -> {final_parts.scheme}")
        if final_parts.netloc.lower() != req_parts.netloc.lower():
            raise ValueError(f"域名跳转: {req_parts.netloc} -> {final_parts.netloc}")
        return response.read(max_bytes).decode("utf8")
