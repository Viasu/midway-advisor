"""Public HTML adapters facade. Delegates to midway.data while keeping full backward compatibility."""
from pathlib import Path
import json
import time

from midway.data.catalog import (
    backup_path_for,
    publish_snapshot,
    read_snapshot,
    sync_catalog,
    validate_snapshot,
)
from midway.data.providers import (
    UA,
    Visible,
    block,
    clean,
    dotacounterpick,
    fetch_html,
    lines,
    midwaystats,
    val,
)

ROOT = Path(__file__).resolve().parent
CAT = json.loads((ROOT / "heroes.json").read_text("utf8"))
CACHE = ROOT / "cache.json"

ms = midwaystats.parse_hero
dp = dotacounterpick.parse_hero


def validate(d):
    return validate_snapshot(d, CAT)


def read():
    return read_snapshot(CACHE, ROOT / "seed.json", CAT, backup_path=backup_path_for(CACHE))


def publish(data):
    publish_snapshot(data, CACHE, CAT, backup_path=backup_path_for(CACHE))


def get(url):
    return fetch_html(url, ua=UA)


def sync(force=False, progress=None):
    return sync_catalog(
        CAT,
        CACHE,
        ROOT / "seed.json",
        backup_path=backup_path_for(CACHE),
        force=force,
        progress=progress,
        fetch=get,
        sleep=lambda sec: time.sleep(sec),
        now=lambda: time.time(),
        ua=UA,
        ms_parser=ms,
        dp_parser=dp,
        read_fn=read,
        publish_fn=publish,
    )


if __name__ == "__main__":
    print(sync(True))
