"""Reference loadouts from the frozen public Midway Builds pages."""

import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path


SNAPSHOT_PATH = Path(__file__).with_name("build_priority.json")
SOURCE = "Midway Builds"
SOURCE_URL = "https://midwaybuilds.me/heroes/"


@lru_cache(maxsize=1)
def _snapshot():
    try:
        data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        return {}
    if not isinstance(data.get("heroes"), dict):
        return {}
    return data


def reference_for(hero: str) -> dict | None:
    """Expose descriptive winning-build frequencies without feeding live rankers."""
    data = _snapshot()
    row = data.get("heroes", {}).get(hero)
    if row is None:
        return None
    return dict(deepcopy(row), source=SOURCE, source_url=f"{SOURCE_URL}{hero}/",
                date=data["date"], game_data=data["game_data"], published_wins=data["published_wins"])
