"""Snapshot validation, atomic publishing with rollback backup, and catalog sync."""
from __future__ import annotations

import json
import math
from pathlib import Path
import time
import urllib.error
import urllib.robotparser
from typing import Callable

from .providers import dotacounterpick, midwaystats
from .providers.base import UA, atomic_write_json, clean, fetch_html, parse_provider_date

SCHEMA_VERSION = 2


def backup_path_for(cache_path: Path) -> Path:
    """Derive the previous-valid-snapshot backup path for a given cache path."""
    path = Path(cache_path)
    return path.with_name(f"{path.stem}.prev{path.suffix}")


def _is_number(value: object) -> bool:
    return type(value) in (int, float) and (type(value) is int or math.isfinite(value))


def _validate_provider(src: dict, key: str, hero: str, *, strict_dates: bool) -> None:
    """Reject malformed or non-finite values before they reach recommendation code."""
    source = midwaystats.SOURCE if key == "ms" else dotacounterpick.SOURCE
    tables = {"items": 5, "start": 3, "aug": 3} if key == "ms" else {"items": 3, "good": 1, "bad": 1}
    lists = {"skills": 6} if key == "ms" else {"start": 1, "later": 1}
    try:
        if not isinstance(src, dict):
            raise ValueError("数据结构无效")
        for name, minimum in tables.items():
            table = src.get(name)
            if not isinstance(table, dict) or len(table) < minimum or not all(
                isinstance(label, str) and label.strip() for label in table
            ):
                raise ValueError(f"数据不完整 {name}")
        for name, minimum in lists.items():
            values = src.get(name)
            if not isinstance(values, list) or len(values) < minimum or not all(
                isinstance(value, str) and value.strip() for value in values
            ):
                raise ValueError(f"数据不完整 {name}")
        date = src.get("date")
        if not isinstance(date, str) or not date.strip():
            raise ValueError("无效页面日期")
        if strict_dates:
            parse_provider_date(key, date)
        if not _is_number(src.get("base")) or not 0 <= src["base"] <= 100:
            raise ValueError("基础胜率无效")
        if not _is_number(src.get("sample")) or src["sample"] <= 0:
            raise ValueError("样本量无效")
        for name in ("items", "start", "aug") if key == "ms" else ("items",):
            for row in src[name].values():
                if not isinstance(row, (list, tuple)) or len(row) < 2 or not all(_is_number(value) for value in row[:2]):
                    raise ValueError(f"统计记录无效 {name}")
                if not 0 <= row[1] <= 100 or row[0] < 0 or (key == "ms" and row[0] > 100):
                    raise ValueError(f"统计记录越界 {name}")
        if key == "dp":
            for name in ("good", "bad"):
                if any(not _is_number(value) or not 0 <= value <= 100 for value in src[name].values()):
                    raise ValueError(f"队友统计无效 {name}")
    except ValueError as error:
        raise ValueError(f"{source} · {hero} · {error}") from error


def validate_snapshot(
    data: dict,
    catalog: dict,
    *,
    strict_dates: bool = False,
) -> dict:
    """Validate that a snapshot covers the full hero catalog and has valid stats."""
    if not isinstance(data, dict) or not isinstance(data.get("heroes"), dict):
        raise ValueError("快照结构无效")
    if not _is_number(data.get("checked")) or data["checked"] < 0:
        raise ValueError("快照检查日期无效")
    if set(data["heroes"]) != set(catalog):
        raise ValueError("英雄名单不完整")

    for hero_key, hero_data in data["heroes"].items():
        if not isinstance(hero_data, dict):
            raise ValueError(f"英雄数据无效 {hero_key}")
        for key in ("ms", "dp"):
            _validate_provider(hero_data.get(key), key, hero_key, strict_dates=strict_dates)

    return data


def read_snapshot(
    cache_path: Path,
    seed_path: Path,
    catalog: dict,
    *,
    backup_path: Path | None = None,
) -> dict:
    """Load the first valid snapshot from cache -> backup -> seed."""
    candidates: list[Path] = [Path(cache_path)]
    if backup_path is not None:
        candidates.append(Path(backup_path))
    candidates.append(Path(seed_path))

    for path in candidates:
        try:
            raw = json.loads(path.read_text("utf8"))
            return validate_snapshot(raw, catalog, strict_dates=True)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
            continue
    raise ValueError("缺少有效快照")


def publish_snapshot(
    data: dict,
    cache_path: Path,
    catalog: dict,
    *,
    backup_path: Path | None = None,
) -> None:
    """Validate and atomically publish a snapshot, preserving any prior valid cache in backup_path."""
    validate_snapshot(data, catalog, strict_dates=True)
    target = Path(cache_path)
    previous = None
    for path in (target, backup_path):
        if path is None:
            continue
        try:
            saved = validate_snapshot(json.loads(Path(path).read_text("utf8")), catalog, strict_dates=True)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
            continue
        for hero, sources in saved["heroes"].items():
            for key, source in sources.items():
                if key in ("ms", "dp"):
                    _reject_date_regression(key, hero, data["heroes"][hero][key], source)
        if path == target:
            previous = saved
    if backup_path is not None and previous is not None:
        atomic_write_json(backup_path, previous)
    atomic_write_json(target, data)


def _reject_date_regression(key: str, hero: str, parsed: dict, prior: dict) -> None:
    if parse_provider_date(key, parsed["date"]) < parse_provider_date(key, prior["date"]):
        source = midwaystats.SOURCE if key == "ms" else dotacounterpick.SOURCE
        raise ValueError(f"{source} · {hero} · 拒绝回退较旧的数据 ({parsed['date']} < {prior['date']})")


def build_snapshot_meta(heroes: dict) -> dict:
    """Build top-level snapshot provenance metadata for all providers."""
    providers_meta: dict[str, dict] = {}
    for key, mod in (("ms", midwaystats), ("dp", dotacounterpick)):
        dates = sorted(
            {
                h[key]["date"]
                for h in heroes.values()
                if isinstance(h, dict) and key in h and isinstance(h[key].get("date"), str)
            }
        )
        patches = sorted(
            {
                h[key]["patch"]
                for h in heroes.values()
                if isinstance(h, dict) and key in h and isinstance(h[key].get("patch"), str) and h[key]["patch"]
            }
        )
        entry: dict = {
            "source": mod.SOURCE,
            "parser_version": mod.PARSER_VERSION,
            "sample_definition": mod.SAMPLE_DEFINITION,
            "page_dates": dates,
        }
        if patches:
            entry["patches"] = patches
        providers_meta[key] = entry
    return {
        "schema_version": SCHEMA_VERSION,
        "providers": providers_meta,
    }


def sync_catalog(
    catalog: dict,
    cache_path: Path,
    seed_path: Path,
    *,
    backup_path: Path | None = None,
    force: bool = False,
    progress: Callable[[str, int, str], None] | None = None,
    fetch: Callable[[str], str] = fetch_html,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
    ua: str = UA,
    ms_parser: Callable[[str], dict] = midwaystats.parse_hero,
    dp_parser: Callable[[str], dict] = dotacounterpick.parse_hero,
    read_fn: Callable[[], dict] | None = None,
    publish_fn: Callable[[dict], None] | None = None,
) -> str:
    """Sync all heroes from both public sources with robots.txt, retries, and date regression guards."""
    reader = read_fn or (lambda: read_snapshot(cache_path, seed_path, catalog, backup_path=backup_path))
    publisher = publish_fn or (
        lambda payload: publish_snapshot(payload, cache_path, catalog, backup_path=backup_path)
    )

    try:
        old = validate_snapshot(reader(), catalog, strict_dates=True)
    except ValueError:
        old = {"checked": 0}

    if not force and 0 <= now() - old["checked"] < 21600:
        return "本地缓存有效"

    heroes: dict[str, dict] = {k: {} for k in catalog}
    for url_idx, key, parse, source in ((2, "ms", ms_parser, midwaystats.SOURCE),
                                       (3, "dp", dp_parser, dotacounterpick.SOURCE)):
        host = "/".join(next(iter(catalog.values()))[url_idx].split("/")[:3])
        policy = urllib.robotparser.RobotFileParser()
        try:
            policy.parse(fetch(host + "/robots.txt").splitlines())
        except urllib.error.HTTPError as err:
            if err.code != 404:
                raise OSError(f"{source} · robots.txt · {err}") from err
            policy.parse([])
        except (OSError, ValueError) as err:
            raise ValueError(f"{source} · robots.txt · {err}") from err

        for idx, (hero_key, entry) in enumerate(catalog.items(), 1):
            if progress:
                progress(key, idx, entry[0])
            url = entry[url_idx]
            if not policy.can_fetch(ua, url):
                raise PermissionError(f"{source} · {hero_key} · 站点不允许同步 {url}")
            sleep(max(2, policy.crawl_delay(ua) or 0))
            try:
                try:
                    text = clean(fetch(url))
                except urllib.error.HTTPError as err:
                    if err.code not in (502, 503, 504):
                        raise
                    sleep(8)
                    text = clean(fetch(url))
                except (TimeoutError, urllib.error.URLError):
                    sleep(8)
                    text = clean(fetch(url))
                if entry[1].lower() not in text.lower():
                    raise ValueError("英雄页不匹配")
                parsed = parse(text)
            except (OSError, ValueError, TypeError, KeyError) as err:
                raise ValueError(f"{source} · {hero_key} · {err}") from err
            _validate_provider(parsed, key, hero_key, strict_dates=True)
            if "heroes" in old and hero_key in old["heroes"] and key in old["heroes"][hero_key]:
                prior = old["heroes"][hero_key][key]
                _reject_date_regression(key, hero_key, parsed, prior)
            heroes[hero_key][key] = parsed

    new_snapshot = {
        "checked": now(),
        "meta": build_snapshot_meta(heroes),
        "heroes": heroes,
    }
    validate_snapshot(new_snapshot, catalog, strict_dates=True)
    publisher(new_snapshot)
    return "已更新全部 " + str(len(catalog)) + " 个英雄"
