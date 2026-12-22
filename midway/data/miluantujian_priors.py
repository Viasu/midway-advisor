"""Load difficulty-weighted build priors derived from miluantujian.com verified runs."""

from copy import deepcopy
from functools import lru_cache
import json
import math
import re
from pathlib import Path

PROFILES_PATH = Path(__file__).with_name("miluantujian_profiles.json")
CATALOG_PATH = Path(__file__).resolve().parents[1] / "vision" / "miluantujian.json"
SOURCE = "Miluan Tujian"
SOURCE_URL = "https://miluantujian.com/#plaza"

_EXTRA_ZH = {
    "devils_will_scroll": "魔鬼意志卷轴",
    "paladin_sword_scroll": "骑士剑卷轴",
    "dagon (level 5)": "达贡之神力(5级)",
}


@lru_cache(maxsize=1)
def _zh_map() -> tuple[dict[str, str], list[tuple[re.Pattern, str]]]:
    mapping = dict(_EXTRA_ZH)
    try:
        cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        for row in cat.get("equipment", ()):
            en = (row.get("en") or "").strip()
            zh = (row.get("zh") or "").strip()
            if en and zh:
                mapping[en.lower()] = zh
                mapping[row["id"].lower()] = zh
    except (OSError, ValueError):
        pass
    # Compile longest-first replacement patterns for free-form advice strings.
    patterns = []
    candidates = (
        k for k in mapping
        if (" " in k and len(k) >= 4)
        or k in _EXTRA_ZH
        or (len(k) >= 4 and k.isascii() and k.isalpha())
    )
    for en in sorted(candidates, key=len, reverse=True):
        patterns.append((re.compile(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])", re.IGNORECASE), mapping[en]))
    return mapping, patterns


def zh_item_name(name: str) -> str:
    """Return the Chinese display name for an equipment ID/English name when known."""
    if not name:
        return name
    mapping, _ = _zh_map()
    key = name.strip().lower().replace("’", "'")
    if key in mapping:
        return mapping[key]
    return name


def localize_text(text: str) -> str:
    """Replace known English equipment names inside a short UI string with Chinese."""
    if not text:
        return text
    _, patterns = _zh_map()
    out = text
    for pat, zh in patterns:
        out = pat.sub(zh, out)
    return out


@lru_cache(maxsize=1)
def _load() -> dict:
    try:
        data = json.loads(PROFILES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        return {}
    if not isinstance(data.get("heroes"), dict):
        return {}
    return data


_EXTRA_SOUVENIR_ALIASES = {
    "bloody_banner": "血腥战旗",
    "dragon_wings": "龙翼",
    "explosive_boots": "爆炸靴",
}

_SLUG_SEP_RE = re.compile(r"[\s\-]+")
_MULTI_US_RE = re.compile(r"_+")


def _norm(name: str) -> str:
    return name.strip().lower().replace("’", "'")


def _slug_key(name: str) -> str:
    cleaned = _norm(name).replace("'", "")
    cleaned = _SLUG_SEP_RE.sub("_", cleaned)
    return _MULTI_US_RE.sub("_", cleaned).strip("_")


@lru_cache(maxsize=1)
def _alias_maps() -> tuple[dict[str, str], dict[str, str]]:
    item_aliases: dict[str, str] = {}
    souvenir_aliases: dict[str, str] = {}
    try:
        cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cat = {}

    for row in cat.get("equipment", ()):
        en = (row.get("en") or "").strip()
        zh = (row.get("zh") or "").strip()
        raw_id = (row.get("id") or "").strip()
        canonical = _slug_key(en or raw_id or zh)
        if not canonical:
            continue
        for variant in (
            en,
            zh,
            raw_id,
            raw_id.removeprefix("dc-"),
            raw_id.removeprefix("item-"),
            raw_id.removeprefix("item_"),
        ):
            key = _slug_key(variant)
            if key:
                item_aliases.setdefault(key, canonical)

    for row in cat.get("souvenirs", ()):
        zh = (row.get("zh") or "").strip()
        raw_id = (row.get("id") or "").strip()
        canonical = _slug_key(zh or raw_id)
        if not canonical:
            continue
        for variant in (
            zh,
            raw_id,
            raw_id.removeprefix("dark-carnival-relic-"),
        ):
            key = _slug_key(variant)
            if key:
                souvenir_aliases.setdefault(key, canonical)

    for en_slug, zh_name in _EXTRA_SOUVENIR_ALIASES.items():
        souvenir_aliases[_slug_key(en_slug)] = _slug_key(zh_name)

    return item_aliases, souvenir_aliases


def canonical_item_key(name: str) -> str:
    """Resolve English, Chinese, or snake_case item identifiers to one canonical key."""
    key = _slug_key(name)
    if not key:
        return key
    item_aliases, _ = _alias_maps()
    return item_aliases.get(key, key)


def canonical_souvenir_key(name: str) -> str:
    """Resolve English, Chinese, or relic-slug souvenir identifiers to one canonical key."""
    key = _slug_key(name)
    if not key:
        return key
    _, souvenir_aliases = _alias_maps()
    return souvenir_aliases.get(key, key)


def hero_profile(hero: str) -> dict | None:
    """Return a copy of the normalized build profile for a hero key, if available."""
    row = _load().get("heroes", {}).get(hero)
    if row is None:
        return None
    return deepcopy(row)


def item_prior_score(hero: str, item_name: str, *, room: int = 0) -> tuple[float, str | None]:
    """Compute Empirical-Bayes smoothed, difficulty-weighted prior bonus for an item.

    Small-sample heroes shrink smoothly toward the global N5+ pick rate so rare
    heroes don't overfit noisy single-run items.
    """
    data = _load()
    row = data.get("heroes", {}).get(hero)
    if not row:
        return 0.0, None
    n = max(0, int(row.get("verified_runs", 0)))
    if n == 0:
        return 0.0, None

    target = canonical_item_key(item_name)
    if not target:
        return 0.0, None
    w_share = 0.0
    found = None
    for entry in row.get("top_items", ()):
        if canonical_item_key(entry["name"]) == target:
            found = entry
            w_share = float(entry.get("weighted_share", 0.0))
            break

    # Do not leak global top-N pick rates onto heroes with zero verified runs for this item.
    if found is None:
        return 0.0, None

    global_share = 0.0
    for g in data.get("global_top_items_n5_plus", ()):
        if canonical_item_key(g["name"]) == target:
            global_share = float(g.get("share", 0.0))
            break

    # Empirical-Bayes shrinkage (prior pseudo-count k=12)
    k = 12.0
    smoothed_share = (n * w_share + k * global_share) / (n + k)

    # Convert smoothed share (%) into a modest additive bonus (0..2.2 pts)
    # Keep early rooms (R0..R3) gentler so players still respect transitional items.
    stage_factor = 0.65 if room <= 3 else 1.0
    bonus = round(min(2.2, (smoothed_share / 25.0) * 1.15) * stage_factor, 2)
    if found.get("count", 0) >= 3 and smoothed_share >= 18.0:
        max_asc = row.get("max_difficulty") or "N5+"
        return bonus, f"图鉴高难验真热门（{w_share:.0f}%，n={n}，最高{max_asc}）"
    return bonus, None


def synergy_bonus(hero: str, candidate: str, owned_items: set[str]) -> tuple[float, str | None]:
    """Return lift-based bonus when candidate pairs strongly with an already-owned item."""
    if not owned_items:
        return 0.0, None
    row = _load().get("heroes", {}).get(hero)
    if not row:
        return 0.0, None
    cand = canonical_item_key(candidate)
    owned = {canonical_item_key(x): x for x in owned_items}
    best_bonus = 0.0
    best_reason = None
    for syn in row.get("item_synergy", ()):
        pair = syn.get("items") or []
        if len(pair) != 2:
            continue
        a, b = canonical_item_key(pair[0]), canonical_item_key(pair[1])
        lift = float(syn.get("lift", 1.0))
        count = int(syn.get("count", 0))
        if count < 3 or lift < 1.25:
            continue
        partner = None
        if a == cand and b in owned:
            partner = owned[b]
        elif b == cand and a in owned:
            partner = owned[a]
        if partner is None:
            continue
        bonus = round(min(2.0, (lift - 1.0) * 0.75 * math.log1p(count) / math.log1p(6)), 2)
        if bonus > best_bonus:
            best_bonus = bonus
            best_reason = f"与已持 {partner} 协同（lift={lift:.2f}，n={count}）"
    return best_bonus, best_reason


def souvenir_trigger_bonus(hero: str, candidate: str, owned_items: set[str]) -> tuple[float, str | None]:
    """Return conditional-trigger bonus when player holds a souvenir strongly tied to candidate."""
    if not owned_items:
        return 0.0, None
    row = _load().get("heroes", {}).get(hero)
    if not row:
        return 0.0, None
    cand = canonical_item_key(candidate)
    owned = {canonical_souvenir_key(x): x for x in owned_items}
    best_bonus = 0.0
    best_reason = None
    for trig in row.get("souvenir_triggers", ()):
        if canonical_item_key(trig.get("item", "")) != cand:
            continue
        sv = trig.get("souvenir", "")
        if canonical_souvenir_key(sv) not in owned:
            continue
        seen = int(trig.get("seen", 0))
        lift = float(trig.get("lift", 1.0))
        cond = float(trig.get("cond_share", 0.0))
        if seen < 3 or lift < 1.5:
            continue
        bonus = round(min(2.6, 0.9 + (lift - 1.5) * 0.45), 2)
        if bonus > best_bonus:
            best_bonus = bonus
            best_reason = f"纪念品 {sv} 强触发（{cond:.0f}%，lift={lift:.2f}）"
    return best_bonus, best_reason


_GENERIC_AUGMENT_PREFIXES = ("item_", "support_", "relic_", "event_npc_")


def _augment_matches_hero(augment_id: str, hero: str | None) -> bool:
    if not hero:
        return True
    aug = augment_id.strip().lower()
    if aug.startswith(_GENERIC_AUGMENT_PREFIXES):
        return True
    hero_prefix = hero.strip().lower().replace("-", "_") + "_"
    return aug.startswith(hero_prefix)


def socket_recommendations(item_name: str, limit: int = 3, *, hero: str | None = None) -> list[dict]:
    """Return top observed socketed augments for an item, filtered to the target hero."""
    data = _load()
    target = canonical_item_key(item_name)
    for k, rows in data.get("top_socketed_augments_sample", {}).items():
        if canonical_item_key(k) == target:
            filtered = [
                {"augment": r[0], "count": r[1]}
                for r in rows
                if _augment_matches_hero(r[0], hero)
            ]
            return filtered[:limit]
    return []


def team_synergy_notes(hero: str, team: set[str]) -> list[str]:
    """Return high-ascension teammate synergy notes observed in 693 N5+ 4-hero clears."""
    if not team:
        return []
    data = _load()
    notes = []
    for row in data.get("top_team_pairs_n5_plus", ()):
        pair = row.get("pair") or []
        if len(pair) != 2:
            continue
        lift = float(row.get("lift", 1.0))
        count = int(row.get("count", 0))
        if lift < 1.25 or count < 10:
            continue
        if hero in pair:
            mate = pair[1] if pair[0] == hero else pair[0]
            if mate in team:
                notes.append(f"{mate} 在图鉴 N5+ 通关队中高频协同（n={count}，lift={lift:.2f}）")
    return notes
