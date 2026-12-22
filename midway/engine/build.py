"""All-hero multi-role build templates, team coverage evaluation, and dynamic route rules (v0.8 T22-T24)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
from typing import Any

from midway.data.providers.base import parse_provider_date
from midway.engine.recipes import RecipeGraph, default_recipe_graph, normalize_entity_id

TEAM_ROLES: tuple[str, ...] = (
    "frontline",
    "waveclear",
    "single_target",
    "sustain_save",
)

ROLE_LABELS: Mapping[str, str] = {
    "frontline": "承伤前排",
    "waveclear": "清杂",
    "single_target": "单体输出",
    "sustain_save": "回复/救援",
}

TEAM_AURA_ITEMS: frozenset[str] = frozenset(
    {
        "Ristul's Devotion",
        "Arcanist's Armor",
        "Boots of Bearing",
        "Guardian Greaves",
        "Assault Cuirass",
        "Shiva's Guard",
    }
)

LOW_SAMPLE_THRESHOLD = 2000
MAX_DATE_SKEW_DAYS = 7
AURA_DUPLICATE_PENALTY = -4

_AURA_ALIASES: Mapping[str, str] = {
    "雷斯图尔的奉献": "Ristul's Devotion",
    "奥术护甲": "Arcanist's Armor",
    "宽容之靴": "Boots of Bearing",
    "卫士胫甲": "Guardian Greaves",
    "强袭胸甲": "Assault Cuirass",
    "希瓦的守护": "Shiva's Guard",
}

_ROOT = Path(__file__).resolve().parents[2]
_HEROES_PATH = _ROOT / "heroes.json"
_SEED_PATH = _ROOT / "seed.json"
_CATALOG_PATH = _ROOT / "midway" / "vision" / "miluantujian.json"

_EXTRA_SOUVENIR_ZH_TO_EN: Mapping[str, str] = {
    "血腥战旗": "bloody_banner",
    "龙翼": "dragon_wings",
    "爆炸靴": "explosive_boots",
}


@lru_cache(maxsize=1)
def _souvenir_zh_to_key() -> dict[str, str]:
    mapping: dict[str, str] = {_norm_key(zh): en for zh, en in _EXTRA_SOUVENIR_ZH_TO_EN.items()}
    try:
        raw = json.loads(_CATALOG_PATH.read_text("utf8"))
    except (OSError, ValueError):
        return mapping
    for row in raw.get("souvenirs", ()):
        zh = (row.get("zh") or "").strip()
        raw_id = (row.get("id") or "").strip()
        if zh and raw_id:
            en_slug = raw_id.removeprefix("dark-carnival-relic-")
            mapping.setdefault(_norm_key(zh), _norm_key(en_slug))
            mapping.setdefault(_norm_key(raw_id), _norm_key(en_slug))
    return mapping


def _souvenir_key(name: str) -> str:
    nk = _norm_key(name)
    return _souvenir_zh_to_key().get(nk, nk)


def _validate_non_empty_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _validate_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _clean_str_tuple(values: Iterable[str], field_name: str) -> tuple[str, ...]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        item = _validate_non_empty_str(raw, field_name).strip()
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    return tuple(cleaned)


def _norm_key(text: str) -> str:
    """Normalize names safely across spaces, hyphens, and apostrophes."""
    cleaned = text.replace("'", "").replace("’", "")
    return normalize_entity_id(cleaned)


_AURA_CANONICAL_MAP: dict[str, str] = {}
for _aura in TEAM_AURA_ITEMS:
    _AURA_CANONICAL_MAP[_norm_key(_aura)] = _aura
    _AURA_CANONICAL_MAP[normalize_entity_id(_aura)] = _aura
for _alias, _canonical in _AURA_ALIASES.items():
    _AURA_CANONICAL_MAP[_norm_key(_alias)] = _canonical
    _AURA_CANONICAL_MAP[normalize_entity_id(_alias)] = _canonical


def resolve_aura_item(item_name: str) -> str | None:
    """Resolve an item name or alias to a canonical TEAM_AURA_ITEMS member, if applicable."""
    if not isinstance(item_name, str) or not item_name.strip():
        return None
    stripped = item_name.strip()
    if stripped in TEAM_AURA_ITEMS:
        return stripped
    return _AURA_CANONICAL_MAP.get(_norm_key(stripped)) or _AURA_CANONICAL_MAP.get(
        normalize_entity_id(stripped)
    )


@dataclass(frozen=True)
class BuildRoute:
    """Structured primary or backup build route for a hero."""

    route_id: str
    name: str
    archetype: str
    souvenir_triggers: tuple[str, ...]
    key_items: tuple[str, ...]
    key_components: tuple[str, ...]
    alternatives: tuple[str, ...]
    skill_focus: tuple[str, ...]
    pivot_conditions: tuple[str, ...]
    evidence_sources: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.route_id, "route_id")
        _validate_non_empty_str(self.name, "name")
        _validate_non_empty_str(self.archetype, "archetype")
        object.__setattr__(
            self, "souvenir_triggers", _clean_str_tuple(self.souvenir_triggers, "souvenir_triggers")
        )
        object.__setattr__(self, "key_items", _clean_str_tuple(self.key_items, "key_items"))
        object.__setattr__(
            self, "key_components", _clean_str_tuple(self.key_components, "key_components")
        )
        object.__setattr__(self, "alternatives", _clean_str_tuple(self.alternatives, "alternatives"))
        object.__setattr__(self, "skill_focus", _clean_str_tuple(self.skill_focus, "skill_focus"))
        object.__setattr__(
            self, "pivot_conditions", _clean_str_tuple(self.pivot_conditions, "pivot_conditions")
        )
        object.__setattr__(
            self, "evidence_sources", _clean_str_tuple(self.evidence_sources, "evidence_sources")
        )


@dataclass(frozen=True)
class HeroProfile:
    """Multi-role hero build profile with primary/backup routes and transparent degradation notes."""

    hero_id: str
    name_zh: str
    name_en: str
    roles: tuple[str, ...]
    primary_route: BuildRoute
    backup_route: BuildRoute
    degradation_notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.hero_id, "hero_id")
        _validate_non_empty_str(self.name_zh, "name_zh")
        _validate_non_empty_str(self.name_en, "name_en")
        roles = _clean_str_tuple(self.roles, "roles")
        if not (1 <= len(roles) <= len(TEAM_ROLES)):
            raise ValueError(f"roles must have 1..{len(TEAM_ROLES)} items, got {roles!r}")
        invalid = [role for role in roles if role not in TEAM_ROLES]
        if invalid:
            raise ValueError(f"Unsupported roles {invalid!r}; valid roles: {TEAM_ROLES}")
        if not isinstance(self.primary_route, BuildRoute):
            raise TypeError("primary_route must be a BuildRoute")
        if not isinstance(self.backup_route, BuildRoute):
            raise TypeError("backup_route must be a BuildRoute")
        if self.primary_route.route_id == self.backup_route.route_id:
            raise ValueError("primary_route and backup_route must have distinct route_id values")
        object.__setattr__(self, "roles", roles)
        object.__setattr__(
            self, "degradation_notes", _clean_str_tuple(self.degradation_notes, "degradation_notes")
        )


@dataclass(frozen=True)
class TeamAssessment:
    """Team composition role coverage and confirmed aura deduplication assessment."""

    known_members: tuple[str, ...]
    is_full_team: bool
    covered_roles: tuple[str, ...]
    missing_roles: tuple[str, ...]
    confirmed_auras: tuple[str, ...]
    aura_penalties: dict[str, int]
    guidance: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "known_members", _clean_str_tuple(self.known_members, "known_members")
        )
        object.__setattr__(
            self, "covered_roles", _clean_str_tuple(self.covered_roles, "covered_roles")
        )
        object.__setattr__(
            self, "missing_roles", _clean_str_tuple(self.missing_roles, "missing_roles")
        )
        object.__setattr__(
            self, "confirmed_auras", _clean_str_tuple(self.confirmed_auras, "confirmed_auras")
        )
        penalties: dict[str, int] = {}
        for item, penalty in dict(self.aura_penalties).items():
            if not isinstance(item, str) or not item.strip():
                raise ValueError("aura_penalties keys must be non-empty strings")
            if isinstance(penalty, bool) or not isinstance(penalty, int) or penalty >= 0:
                raise ValueError("aura_penalties values must be negative integers")
            penalties[item] = penalty
        object.__setattr__(self, "aura_penalties", penalties)
        object.__setattr__(self, "guidance", _clean_str_tuple(self.guidance, "guidance"))


@dataclass(frozen=True)
class DynamicRouteDecision:
    """Result of souvenir-driven, shop-miss-aware, lock-respecting route selection."""

    hero_id: str
    active_route: BuildRoute
    switched_to_backup: bool
    route_locked: bool
    pivot_suggested: bool
    adjusted_skills: tuple[str, ...]
    adjusted_targets: tuple[str, ...]
    reasons: tuple[str, ...]
    gaps: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.hero_id, "hero_id")
        if not isinstance(self.active_route, BuildRoute):
            raise TypeError("active_route must be a BuildRoute")
        object.__setattr__(
            self, "adjusted_skills", _clean_str_tuple(self.adjusted_skills, "adjusted_skills")
        )
        object.__setattr__(
            self, "adjusted_targets", _clean_str_tuple(self.adjusted_targets, "adjusted_targets")
        )
        object.__setattr__(self, "reasons", _clean_str_tuple(self.reasons, "reasons"))
        object.__setattr__(self, "gaps", _clean_str_tuple(self.gaps, "gaps"))


@dataclass(frozen=True)
class _RouteSpec:
    route_id: str
    name: str
    archetype: str
    souvenir_triggers: tuple[str, ...]
    key_items: tuple[str, ...]
    key_components: tuple[str, ...]
    alternatives: tuple[str, ...]
    skill_focus: tuple[str, ...]
    pivot_conditions: tuple[str, ...]


@dataclass(frozen=True)
class _HeroSpec:
    roles: tuple[str, ...]
    primary: _RouteSpec
    backup: _RouteSpec


_HERO_SPECS: Mapping[str, _HeroSpec] = {
    "legion-commander": _HeroSpec(
        roles=("frontline", "single_target"),
        primary=_RouteSpec(
            route_id="legion-commander:primary_physical_frontline",
            name="决斗物理前排主线",
            archetype="frontline_physical",
            souvenir_triggers=("Stonehall Gauntlet", "Commander's Warhorn"),
            key_items=("Daedalus", "Aghanim's Shard", "Ristul's Devotion", "Assault Cuirass", "Satanic"),
            key_components=("Sabatons of Mordiggian", "Crystalys", "Hyperstone"),
            alternatives=("Watcher's Gaze", "Sange and Yasha", "Treads of Ermacor", "Black King Bar"),
            skill_focus=("Overwhelming Odds", "Moment of Courage", "Gladiators, Unite!", "Press The Attack"),
            pivot_conditions=(
                "连续两次不同商店未见核心物理主件或吸血组件",
                "开局确认冷却/法系向纪念品（如 Bronze Legion Emblem、Pyrebrand）",
            ),
        ),
        backup=_RouteSpec(
            route_id="legion-commander:backup_aura_cdr",
            name="冷却光环承伤备选",
            archetype="frontline_aura_cdr",
            souvenir_triggers=("Bronze Legion Emblem", "Pyrebrand"),
            key_items=("Spell Prism", "Arcanist's Armor", "Octarine Core", "Watcher's Gaze", "Aghanim's Scepter"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Apex", "Vindicator's Axe", "Sabatons of Mordiggian", "Wind Waker"),
            skill_focus=("Gladiators, Unite!", "Press The Attack", "Overwhelming Odds", "Moment of Courage"),
            pivot_conditions=(
                "队友未确认团队护甲光环且物理暴击件迟迟不来",
                "需要高频释放强攻与终极技能维持前排站场",
            ),
        ),
    ),
    "sniper": _HeroSpec(
        roles=("single_target", "waveclear"),
        primary=_RouteSpec(
            route_id="sniper:primary_ranged_crit",
            name="远程射程暴击主线",
            archetype="ranged_single_target",
            souvenir_triggers=("Training Scope", "Side Gunner", "Zaru'Kina Cape"),
            key_items=("Ballista", "Daedalus", "Hydra's Breath", "Mjollnir", "Satanic"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Moon Shard", "Aghanim's Shard", "Apex", "Black King Bar"),
            skill_focus=("Headshot", "Take Aim", "Shrapnel", "Assassinate"),
            pivot_conditions=(
                "连续两次不同商店未见弩炮组件或大炮核心",
                "开局确认榴弹/散射向纪念品（如 Flak Bombs、Drum Magazine）",
            ),
        ),
        backup=_RouteSpec(
            route_id="sniper:backup_flak_waveclear",
            name="霰弹散射清杂备选",
            archetype="ranged_waveclear",
            souvenir_triggers=("Flak Bombs", "Drum Magazine", "Sawed-off Barrel"),
            key_items=("Mjollnir", "Hurricane Pike", "Treads of Ermacor", "Watcher's Gaze", "Vindicator's Axe"),
            key_components=("Dragon Lance", "Force Staff", "Maelstrom"),
            alternatives=("Slippers of the Abyss", "Apex", "Satanic", "Aghanim's Shard"),
            skill_focus=("Shrapnel", "Assassinate", "Headshot", "Take Aim"),
            pivot_conditions=(
                "队伍清杂压力较大或远程暴击组件短缺",
                "需要推推长戟与移速属性维持安全输出距离",
            ),
        ),
    ),
    "lina": _HeroSpec(
        roles=("waveclear", "single_target"),
        primary=_RouteSpec(
            route_id="lina:primary_fiery_carry",
            name="炽魂攻速混伤主线",
            archetype="ranged_hybrid_carry",
            souvenir_triggers=("Dragon Wings", "Splintered Bolt", "Brightest Core"),
            key_items=("Aghanim's Shard", "Daedalus", "Hydra's Breath", "Ballista", "Mjollnir"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Black King Bar", "Vindicator's Axe", "Parasma", "Satanic"),
            skill_focus=("Fiery Soul", "Dragon Slave", "Light Strike Array", "Laguna Blade"),
            pivot_conditions=(
                "连续两次不同商店未见物理远程核心件",
                "开局确认法术冷却向纪念品（如 Keen Beacon、Smoldering Soul、Gorgon's Gem）",
            ),
        ),
        backup=_RouteSpec(
            route_id="lina:backup_spell_caster",
            name="法术连招冷却备选",
            archetype="spell_waveclear",
            souvenir_triggers=("Keen Beacon", "Smoldering Soul", "Gorgon's Gem"),
            key_items=("Aghanim's Scepter", "Octarine Core", "Khanda", "Bloodstone", "Parasma"),
            key_components=("Quickening Charm", "Kaya", "Octarine Core"),
            alternatives=("Spell Prism", "Black King Bar", "Wind Waker", "Aghanim's Shard"),
            skill_focus=("Dragon Slave", "Light Strike Array", "Laguna Blade", "Fiery Soul"),
            pivot_conditions=(
                "物理攻速暴击件连续缺席而法核件先成",
                "需要高频技能清杂与法术吸血维持生存",
            ),
        ),
    ),
    "gyrocopter": _HeroSpec(
        roles=("waveclear", "single_target"),
        primary=_RouteSpec(
            route_id="gyrocopter:primary_flak_carry",
            name="高射火炮暴击主线",
            archetype="ranged_flak_carry",
            souvenir_triggers=("Wingman's Badge", "Slyrak's Heart", "Zaru'Kina Cape"),
            key_items=("Daedalus", "Hydra's Breath", "Satanic", "Mjollnir", "Ballista"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Aghanim's Scepter", "Vindicator's Axe", "Swift Blink", "Black King Bar"),
            skill_focus=("Flak Cannon", "Rocket Barrage", "Call Down", "Homing Missile"),
            pivot_conditions=(
                "连续两次不同商店未见暴击与远程核心件",
                "开局确认导弹/法系向纪念品（如 Napalm Array、Rocket Rig、Aviator's Radio）",
            ),
        ),
        backup=_RouteSpec(
            route_id="gyrocopter:backup_rocket_cdr",
            name="导弹冷却法系备选",
            archetype="spell_waveclear_cdr",
            souvenir_triggers=("Napalm Array", "Rocket Rig", "Aviator's Radio"),
            key_items=("Aghanim's Shard", "Aghanim's Scepter", "Spell Prism", "Watcher's Gaze", "Starforge"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Octarine Core", "Wind Waker", "Satanic", "Force Boots"),
            skill_focus=("Rocket Barrage", "Homing Missile", "Call Down", "Flak Cannon"),
            pivot_conditions=(
                "物理成装迟迟未出且技能冷却件更容易成形",
                "需要靠高频弹幕与追踪导弹处理高压波次",
            ),
        ),
    ),
    "kunkka": _HeroSpec(
        roles=("frontline", "waveclear"),
        primary=_RouteSpec(
            route_id="kunkka:primary_tidebringer_frontline",
            name="潮汐前排溅射主线",
            archetype="frontline_cleave",
            souvenir_triggers=("Captain's Wheel", "Claddish Cutlass"),
            key_items=("Aghanim's Scepter", "Daedalus", "Aghanim's Shard", "Ristul's Devotion", "Sabatons of Mordiggian"),
            key_components=("Crystalys", "Sabatons of Mordiggian", "Quickening Charm"),
            alternatives=("Penta-Edged Sword", "Assault Cuirass", "Satanic", "Black King Bar"),
            skill_focus=("Tidebringer", "Torrent", "Ghostship", "X Marks the Spot"),
            pivot_conditions=(
                "连续两次不同商店未见物理溅射或前排主件",
                "开局确认幽灵船/冷却控制纪念品（如 Tiny Boat、Slom Whistle、Grand Magus Staff）",
            ),
        ),
        backup=_RouteSpec(
            route_id="kunkka:backup_ship_caster",
            name="幽灵船冷却控制备选",
            archetype="frontline_spell_cdr",
            souvenir_triggers=("Tiny Boat", "Sea Legs", "Slom Whistle", "Grand Magus Staff"),
            key_items=("Octarine Core", "Spell Prism", "Timeless Relic", "Arcanist's Armor", "Wind Waker"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Vermillion Robe", "Aghanim's Scepter", "Ristul's Devotion", "Force Boots"),
            skill_focus=("Torrent", "Ghostship", "X Marks the Spot", "Tidebringer"),
            pivot_conditions=(
                "需要高频船油减伤与洪流控场替团队稳定阵线",
                "商店优先给出冷却缩减与保命装组件",
            ),
        ),
    ),
    "axe": _HeroSpec(
        roles=("frontline", "waveclear"),
        primary=_RouteSpec(
            route_id="axe:primary_helix_frontline",
            name="反击螺旋承伤清杂主线",
            archetype="frontline_thorns",
            souvenir_triggers=("Raging Rotor", "Bloody Banner", "Rigwarl's Backplate"),
            key_items=("Aghanim's Scepter", "Aghanim's Shard", "Ristul's Devotion", "Assault Cuirass", "Shiva's Guard"),
            key_components=("Sabatons of Mordiggian", "Vanguard", "Quickening Charm"),
            alternatives=("Sabatons of Mordiggian", "Black King Bar", "Penta-Edged Sword", "Wind Waker"),
            skill_focus=("Counter Helix", "Berserker's Call", "Battle Hunger", "Culling Blade"),
            pivot_conditions=(
                "连续两次不同商店未见前排护甲与核心肉装",
                "开局确认战吼冷却/功能纪念品（如 Executioner's Whetstone、Slom Whistle、Fundamental Threads）",
            ),
        ),
        backup=_RouteSpec(
            route_id="axe:backup_call_utility",
            name="战吼冷却功能备选",
            archetype="frontline_cdr_utility",
            souvenir_triggers=("Executioner's Whetstone", "Bloody Stew", "Slom Whistle", "Fundamental Threads"),
            key_items=("Timeless Relic", "Arcanist's Armor", "Spell Prism", "Wind Waker", "Elven Tunic"),
            key_components=("Quickening Charm", "Octarine Core", "Force Staff"),
            alternatives=("Octarine Core", "Ristul's Devotion", "Shiva's Guard", "Force Boots"),
            skill_focus=("Berserker's Call", "Battle Hunger", "Counter Helix", "Culling Blade"),
            pivot_conditions=(
                "队伍护甲光环已由队友覆盖或传统肉装卡手",
                "转为高频狂战士之吼控场与功能自保",
            ),
        ),
    ),
    "snapfire": _HeroSpec(
        roles=("waveclear", "single_target"),
        primary=_RouteSpec(
            route_id="snapfire:primary_shredder_ranged",
            name="霹雳铁手物理远程主线",
            archetype="ranged_burst",
            souvenir_triggers=("Spread Shooter", "Side Gunner", "Autocannon"),
            key_items=("Daedalus", "Hydra's Breath", "Ballista", "Satanic", "Watcher's Gaze"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Crystalys"),
            alternatives=("Treads of Ermacor", "Apex", "Vindicator's Axe", "Black King Bar"),
            skill_focus=("Lil' Shredder", "Scatterblast", "Mortimer Kisses", "Firesnap Cookie"),
            pivot_conditions=(
                "连续两次不同商店未见物理远程核心与吸血件",
                "开局确认炮台/法系支援纪念品（如 Dragon Shells、Sugarsnaps、Keen Beacon）",
            ),
        ),
        backup=_RouteSpec(
            route_id="snapfire:backup_artillery_caster",
            name="蜥蜴炮台支援备选",
            archetype="waveclear_utility",
            souvenir_triggers=("Dragon Shells", "Sugarsnaps", "Keen Beacon"),
            key_items=("Treads of Ermacor", "Apex", "Paladin Sword", "Slippers of the Abyss", "Vindicator's Axe"),
            key_components=("Quickening Charm", "Kaya", "Force Staff"),
            alternatives=("Wind Waker", "Spell Prism", "Watcher's Gaze", "Force Boots"),
            skill_focus=("Scatterblast", "Mortimer Kisses", "Firesnap Cookie", "Lil' Shredder"),
            pivot_conditions=(
                "缺少远程物理组件且队伍需要远程轰炸清杂",
                "利用饼干位移与炮台火力维持安全站位",
            ),
        ),
    ),
    "hoodwink": _HeroSpec(
        roles=("waveclear", "single_target"),
        primary=_RouteSpec(
            route_id="hoodwink:primary_acorn_ranged",
            name="橡果弹射物理主线",
            archetype="ranged_ricochet",
            souvenir_triggers=("Seed Repeater", "Side Gunner", "Yurnero's Katana"),
            key_items=("Daedalus", "Hydra's Breath", "Mjollnir", "Ballista", "Treads of Ermacor"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Watcher's Gaze", "Butterfly", "Apex", "Satanic"),
            skill_focus=("Acorn Shot", "Bushwhack", "Scurry", "Sharpshooter"),
            pivot_conditions=(
                "连续两次不同商店未见电锤/大炮/弩炮主件",
                "开局确认控制游走纪念品（如 Conifer Caltrops、Bandit's Net、Squirrel Scope）",
            ),
        ),
        backup=_RouteSpec(
            route_id="hoodwink:backup_sharpshooter_utility",
            name="狙击控制机动备选",
            archetype="ranged_mobility_control",
            souvenir_triggers=("Conifer Caltrops", "Bandit's Net", "Squirrel Scope"),
            key_items=("Swift Blink", "Telescope", "Watcher's Gaze", "Moon Shard", "Butterfly"),
            key_components=("Dragon Lance", "Force Staff", "Quickening Charm"),
            alternatives=("Hurricane Pike", "Wind Waker", "Apex", "Black King Bar"),
            skill_focus=("Sharpshooter", "Bushwhack", "Scurry", "Acorn Shot"),
            pivot_conditions=(
                "橡果暴击件未及时成形，转向机动狙击与范围控制",
                "高压房间需要额外位移与视野拉扯能力",
            ),
        ),
    ),
    "timbersaw": _HeroSpec(
        roles=("frontline", "waveclear"),
        primary=_RouteSpec(
            route_id="timbersaw:primary_reactive_frontline",
            name="活性护甲前排锯盘主线",
            archetype="frontline_spell_bruiser",
            souvenir_triggers=("Barbed Plate", "Warped Saw", "Lifeline Chain"),
            key_items=("Aghanim's Shard", "Guardian Greaves", "Kaya and Sange", "Aghanim's Scepter", "Shiva's Guard"),
            key_components=("Kaya", "Sange", "Quickening Charm"),
            alternatives=("Octarine Core", "Ristul's Devotion", "Force Boots", "Black King Bar"),
            skill_focus=("Whirling Death", "Reactive Armor", "Chakram", "Timber Chain"),
            pivot_conditions=(
                "连续两次不同商店未见前排续航与法坦主件",
                "开局确认冷却/法术增幅纪念品（如 Whirlwind Rig、Keen Beacon、Voodoo Staff、Gorgon's Gem）",
            ),
        ),
        backup=_RouteSpec(
            route_id="timbersaw:backup_chakram_cdr",
            name="锯齿冷却法坦备选",
            archetype="waveclear_cdr",
            souvenir_triggers=("Whirlwind Rig", "Keen Beacon", "Voodoo Staff", "Gorgon's Gem"),
            key_items=("Octarine Core", "Spell Prism", "Arcanist's Armor", "Timeless Relic", "Force Boots"),
            key_components=("Quickening Charm", "Octarine Core", "Force Staff"),
            alternatives=("Trickster Cloak", "Apex", "Wind Waker", "Shiva's Guard"),
            skill_focus=("Chakram", "Whirling Death", "Timber Chain", "Reactive Armor"),
            pivot_conditions=(
                "需要高频锯盘清杂与冷却缩减撑起中期节奏",
                "团队光环鞋已由队友确认，避免重复投入",
            ),
        ),
    ),
    "troll-warlord": _HeroSpec(
        roles=("single_target", "frontline"),
        primary=_RouteSpec(
            route_id="troll-warlord:primary_fervor_duelist",
            name="热血战魂近战吸血主线",
            archetype="melee_single_target",
            souvenir_triggers=("Rage Band", "Berserker's Kit", "Yurnero's Katana"),
            key_items=("Daedalus", "Aghanim's Shard", "Satanic", "Aghanim's Scepter", "Butterfly"),
            key_components=("Crystalys", "Morbid Mask", "Sabatons of Mordiggian"),
            alternatives=("Treads of Ermacor", "Sabatons of Mordiggian", "Vindicator's Axe", "Black King Bar"),
            skill_focus=("Fervor", "Whirling Axes (Melee)", "Battle Trance", "Berserker's Rage"),
            pivot_conditions=(
                "连续两次不同商店未见近战暴击或撒旦吸血组件",
                "开局确认飞斧/远程拉扯纪念品（如 Hypnotic Salts、Trick Hatchets、Side Gunner）",
            ),
        ),
        backup=_RouteSpec(
            route_id="troll-warlord:backup_ranged_axes",
            name="飞斧远程拉扯备选",
            archetype="hybrid_ranged_kiting",
            souvenir_triggers=("Hypnotic Salts", "Trick Hatchets", "Side Gunner", "Flightless Tachi"),
            key_items=("Ballista", "Penta-Edged Sword", "Apex", "Vindicator's Axe", "Watcher's Gaze"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Treads of Ermacor"),
            alternatives=("Sabatons of Mordiggian", "Satanic", "Treads of Ermacor", "Hurricane Pike"),
            skill_focus=("Whirling Axes (Melee)", "Fervor", "Berserker's Rage", "Battle Trance"),
            pivot_conditions=(
                "近战贴脸压力过高且远程组件先到齐",
                "利用远程形态与击退效果维持持续输出",
            ),
        ),
    ),
    "muerta": _HeroSpec(
        roles=("single_target", "waveclear"),
        primary=_RouteSpec(
            route_id="muerta:primary_gunslinger_ranged",
            name="神枪在手远程输出主线",
            archetype="ranged_magic_carry",
            souvenir_triggers=("Deadeye Flintlocks", "Side Gunner", "Gatling Core"),
            key_items=("Daedalus", "Hydra's Breath", "Mjollnir", "Ballista", "Parasma"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Treads of Ermacor", "Apex", "Vindicator's Axe", "Satanic"),
            skill_focus=("Gunslinger", "Pierce the Veil", "Dead Shot", "The Calling"),
            pivot_conditions=(
                "连续两次不同商店未见远程攻速暴击主件",
                "开局确认越界法核自保纪念品（如 Veilwalker's Shroud、Revenant Charm、Gorgon's Gem）",
            ),
        ),
        backup=_RouteSpec(
            route_id="muerta:backup_veil_caster",
            name="越界法核自保备选",
            archetype="spell_burst_save",
            souvenir_triggers=("Veilwalker's Shroud", "Revenant Charm", "Restless Round", "Gorgon's Gem"),
            key_items=("Wind Waker", "Parasma", "Vindicator's Axe", "Apex", "Treads of Ermacor"),
            key_components=("Kaya", "Quickening Charm", "Force Staff"),
            alternatives=("Octarine Core", "Spell Prism", "Black King Bar", "Ballista"),
            skill_focus=("Dead Shot", "Pierce the Veil", "The Calling", "Gunslinger"),
            pivot_conditions=(
                "高压房间缺少前排保护，需要吹风自保与法系爆发",
                "商店优先刷新法术组件而非远程物理件",
            ),
        ),
    ),
    "windranger": _HeroSpec(
        roles=("single_target", "waveclear"),
        primary=_RouteSpec(
            route_id="windranger:primary_focus_fire",
            name="集中火力单体暴击主线",
            archetype="ranged_single_target",
            souvenir_triggers=("Bladed Fletchettes", "Sunbreeze Twine", "Behemoth's Sinew"),
            key_items=("Daedalus", "Hydra's Breath", "Mjollnir", "Satanic", "Ballista"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Treads of Ermacor", "Watcher's Gaze", "Black King Bar", "Apex"),
            skill_focus=("Focus Fire", "Windrun", "Powershot", "Shackleshot"),
            pivot_conditions=(
                "连续两次不同商店未见集中火力核心输出件",
                "开局确认散射/法核混伤纪念品（如 Scattering Prism、Grand Magus Staff）",
            ),
        ),
        backup=_RouteSpec(
            route_id="windranger:backup_powershot_hybrid",
            name="强力击混伤清杂备选",
            archetype="hybrid_waveclear",
            souvenir_triggers=("Scattering Prism", "Grand Magus Staff", "Nightsilver Glaive"),
            key_items=("Trident", "Apex", "Treads of Ermacor", "Watcher's Gaze", "Paladin Sword"),
            key_components=("Kaya", "Quickening Charm", "Dragon Lance"),
            alternatives=("Spell Prism", "Wind Waker", "Ballista", "Satanic"),
            skill_focus=("Powershot", "Windrun", "Shackleshot", "Focus Fire"),
            pivot_conditions=(
                "队伍清杂不足或物理大件缺失，转向强力击高频消耗",
                "三叉戟与属性件更容易在中期合成",
            ),
        ),
    ),
    "mars": _HeroSpec(
        roles=("frontline", "waveclear"),
        primary=_RouteSpec(
            route_id="mars:primary_arena_frontline",
            name="竞技场前排护盾主线",
            archetype="frontline_control",
            souvenir_triggers=("Colosseum", "Legion Standard", "Total Rebuke"),
            key_items=("Aghanim's Scepter", "Aghanim's Shard", "Ristul's Devotion", "Sabatons of Mordiggian", "Spell Prism"),
            key_components=("Sabatons of Mordiggian", "Quickening Charm", "Kaya"),
            alternatives=("Wind Waker", "Assault Cuirass", "Black King Bar", "Octarine Core"),
            skill_focus=("God's Rebuke", "Bulwark", "Arena Of Blood", "Spear of Mars"),
            pivot_conditions=(
                "连续两次不同商店未见前排核心与护盾件",
                "开局确认冷却/范围光环纪念品（如 Boomstick、Rizzrak's Saw、Fundamental Threads）",
            ),
        ),
        backup=_RouteSpec(
            route_id="mars:backup_cdr_aura",
            name="冷却光环控制备选",
            archetype="frontline_cdr_aura",
            souvenir_triggers=("Boomstick", "Rizzrak's Saw", "Fundamental Threads", "Nishai Totem"),
            key_items=("Octarine Core", "Arcanist's Armor", "Wind Waker", "Apex", "Havoc Hammer"),
            key_components=("Quickening Charm", "Octarine Core", "Force Staff"),
            alternatives=("Spell Prism", "Ristul's Devotion", "Force Boots", "Timeless Relic"),
            skill_focus=("Spear of Mars", "Arena Of Blood", "God's Rebuke", "Bulwark"),
            pivot_conditions=(
                "队友已覆盖传统前排件或需要高频竞技场控场",
                "商店优先刷出冷却缩减与吹风保命组件",
            ),
        ),
    ),
    "crystal-maiden": _HeroSpec(
        roles=("waveclear", "sustain_save"),
        primary=_RouteSpec(
            route_id="crystal-maiden:primary_freezing_waveclear",
            name="极寒领域清杂冷却主线",
            archetype="spell_waveclear_cdr",
            souvenir_triggers=("Miniature Igloo", "Arctic Coat", "Keen Beacon"),
            key_items=("Aghanim's Shard", "Aghanim's Scepter", "Octarine Core", "Spell Prism", "Wind Waker"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Black King Bar", "Timeless Relic", "Devil's Will", "Force Boots"),
            skill_focus=("Crystal Nova", "Freezing Field", "Frostbite", "Arcane Aura"),
            pivot_conditions=(
                "连续两次不同商店未见核心冷却或魔晶/A杖件",
                "开局确认团队光环/救援纪念品（如 Frosty Locket、Chilling Cane、Fundamental Threads）",
            ),
        ),
        backup=_RouteSpec(
            route_id="crystal-maiden:backup_aura_support",
            name="团队光环救援备选",
            archetype="sustain_aura_save",
            souvenir_triggers=("Frosty Locket", "Chilling Cane", "Fundamental Threads"),
            key_items=("Boots of Bearing", "Arcanist's Armor", "Wand of the Brine", "Timeless Relic", "Trickster Cloak"),
            key_components=("Quickening Charm", "Force Staff", "Kaya"),
            alternatives=("Wind Waker", "Spell Prism", "Guardian Greaves", "Aghanim's Shard"),
            skill_focus=("Arcane Aura", "Frostbite", "Crystal Nova", "Freezing Field"),
            pivot_conditions=(
                "全队缺少回复救援或蓝量续航，优先补团队功能光环",
                "输出法核件连续缺席时转保命与控场支援",
            ),
        ),
    ),
    "dark-seer": _HeroSpec(
        roles=("frontline", "waveclear", "sustain_save"),
        primary=_RouteSpec(
            route_id="dark-seer:primary_ionshell_waveclear",
            name="离子外壳聚怪清杂主线",
            archetype="frontline_waveclear",
            souvenir_triggers=("Pocket Mirror", "Ishkafel's Kaleidoscope", "Keen Beacon"),
            key_items=("Aghanim's Shard", "Aghanim's Scepter", "Ristul's Devotion", "Octarine Core", "Shiva's Guard"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Wind Waker", "Spell Prism", "Book of the Dead", "Guardian Greaves"),
            skill_focus=("Ion Shell", "Vacuum", "Wall of Replica", "Surge"),
            pivot_conditions=(
                "连续两次不同商店未见冷却与清杂核心件",
                "开局确认机动/光环救援纪念品（如 Quantum Knuckles、Damathryx' Belt、Explosive Boots）",
            ),
        ),
        backup=_RouteSpec(
            route_id="dark-seer:backup_surge_aura",
            name="奔腾救援光环备选",
            archetype="sustain_aura_save",
            souvenir_triggers=("Quantum Knuckles", "Damathryx' Belt", "Explosive Boots"),
            key_items=("Timeless Relic", "Arcanist's Armor", "Wind Waker", "Wand of the Brine", "Giant's Ring"),
            key_components=("Quickening Charm", "Force Staff", "Vanguard"),
            alternatives=("Trickster Cloak", "Ristul's Devotion", "Boots of Bearing", "Force Boots"),
            skill_focus=("Surge", "Vacuum", "Ion Shell", "Wall of Replica"),
            pivot_conditions=(
                "高压房间需要奔腾拉扯与解控救援",
                "避免与队友已确认光环重复时优先转保命控制件",
            ),
        ),
    ),
    "spirit-breaker": _HeroSpec(
        roles=("frontline", "waveclear"),
        primary=_RouteSpec(
            route_id="spirit-breaker:primary_charge_frontline",
            name="冲撞巨力重击清杂主线",
            archetype="frontline_mobility_waveclear",
            souvenir_triggers=("Planeshifting Gauntlets", "Frenzied Whistle", "Imperator's Regalia"),
            key_items=("Aghanim's Scepter", "Trident", "Octarine Core", "Aghanim's Shard", "Sabatons of Mordiggian"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Wind Waker", "Spell Prism", "Black King Bar", "Ristul's Devotion"),
            skill_focus=("Greater Bash", "Charge of Darkness", "Bulldoze", "Nether Strike"),
            pivot_conditions=(
                "连续两次不同商店未见三叉戟/冷却核心件",
                "开局确认承伤防御纪念品（如 Heavy Dice、Explosive Boots）",
            ),
        ),
        backup=_RouteSpec(
            route_id="spirit-breaker:backup_bulldoze_aura",
            name="威吓承伤光环备选",
            archetype="frontline_aura_save",
            souvenir_triggers=("Heavy Dice", "Explosive Boots"),
            key_items=("Arcanist's Armor", "Timeless Relic", "Wind Waker", "Trickster Cloak", "Vermillion Robe"),
            key_components=("Quickening Charm", "Force Staff", "Vanguard"),
            alternatives=("Ristul's Devotion", "Assault Cuirass", "Sabatons of Mordiggian", "Force Boots"),
            skill_focus=("Bulldoze", "Greater Bash", "Charge of Darkness", "Nether Strike"),
            pivot_conditions=(
                "团队前排压力极大且输出件迟迟不来",
                "转向高抗性站场与团队光环支援",
            ),
        ),
    ),
    "bex": _HeroSpec(
        roles=("waveclear", "sustain_save"),
        primary=_RouteSpec(
            route_id="bex:primary_summon_waveclear",
            name="召唤清杂冷却主线",
            archetype="summon_waveclear",
            souvenir_triggers=("Bloated Bilesac", "Curse Whistle", "Keen Beacon"),
            key_items=("Aghanim's Shard", "Aghanim's Scepter", "Octarine Core", "Wind Waker", "Ristul's Devotion"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Spell Prism", "Boots of Bearing", "Trickster Cloak", "Vermillion Robe"),
            skill_focus=("Cosmic Horrors", "Shriek of Shuggoth", "The Howling Mass", "Eldritch Grasp"),
            pivot_conditions=(
                "连续两次不同商店未见核心冷却与召唤增幅件",
                "开局确认团队光环/功能纪念品（如 Engorger's Orb、Fertile Wraps、Gorgon's Gem）",
            ),
        ),
        backup=_RouteSpec(
            route_id="bex:backup_aura_utility",
            name="团队光环减益备选",
            archetype="sustain_aura_utility",
            souvenir_triggers=("Engorger's Orb", "Fertile Wraps", "Gorgon's Gem"),
            key_items=("Boots of Bearing", "Arcanist's Armor", "Assault Cuirass", "Spell Prism", "Starforge"),
            key_components=("Quickening Charm", "Force Staff", "Kaya"),
            alternatives=("Wind Waker", "Ristul's Devotion", "Trickster Cloak", "Timeless Relic"),
            skill_focus=("The Howling Mass", "Eldritch Grasp", "Cosmic Horrors", "Shriek of Shuggoth"),
            pivot_conditions=(
                "团队缺少群体光环与救援功能，优先补充功能装",
                "召唤核心件连续缺席时转为控制与光环位",
            ),
        ),
    ),
    "venomancer": _HeroSpec(
        roles=("waveclear", "sustain_save"),
        primary=_RouteSpec(
            route_id="venomancer:primary_ward_waveclear",
            name="瘟疫守卫阵地清杂主线",
            archetype="zone_waveclear",
            souvenir_triggers=("Serpent Locket", "Nesting Urn", "Keen Beacon"),
            key_items=("Aghanim's Shard", "Aghanim's Scepter", "Octarine Core", "Wind Waker", "Trident"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Spell Prism", "Boots of Bearing", "Trickster Cloak", "Apex"),
            skill_focus=("Plague Ward", "Venomous Gale", "Noxious Plague", "Snakekiss"),
            pivot_conditions=(
                "连续两次不同商店未见守卫冷却核心件",
                "开局确认毒素光环/远程纪念品（如 Spiteblood Gland、Miasma Fang、Gorgon's Gem）",
            ),
        ),
        backup=_RouteSpec(
            route_id="venomancer:backup_plague_aura",
            name="毒素光环功能备选",
            archetype="utility_aura_kiting",
            souvenir_triggers=("Spiteblood Gland", "Miasma Fang", "Gorgon's Gem"),
            key_items=("Boots of Bearing", "Arcanist's Armor", "Ristul's Devotion", "Spell Prism", "Ballista"),
            key_components=("Quickening Charm", "Dragon Lance", "Force Staff"),
            alternatives=("Trickster Cloak", "Wind Waker", "Apex", "Guardian Greaves"),
            skill_focus=("Venomous Gale", "Snakekiss", "Plague Ward", "Noxious Plague"),
            pivot_conditions=(
                "阵地法核件不足，转向光环支援与风筝牵制",
                "队友已确认同类光环时优先取棱镜与风杖保命",
            ),
        ),
    ),
    "dawnbreaker": _HeroSpec(
        roles=("frontline", "sustain_save", "waveclear"),
        primary=_RouteSpec(
            route_id="dawnbreaker:primary_starbreaker_frontline",
            name="星破天惊前排治疗主线",
            archetype="frontline_bruiser_sustain",
            souvenir_triggers=("Solar Battery", "Sunward Armor", "Gleaming Hammer"),
            key_items=("Aghanim's Shard", "Daedalus", "Ristul's Devotion", "Sabatons of Mordiggian", "Assault Cuirass"),
            key_components=("Crystalys", "Sabatons of Mordiggian", "Quickening Charm"),
            alternatives=("Aghanim's Scepter", "Vindicator's Axe", "Penta-Edged Sword", "Satanic"),
            skill_focus=("Starbreaker", "Luminosity", "Solar Guardian", "Celestial Hammer"),
            pivot_conditions=(
                "连续两次不同商店未见前排物理与暴击主件",
                "开局确认天光支援/法系纪念品（如 Pulsar Explosion、Nishai Totem）",
            ),
        ),
        backup=_RouteSpec(
            route_id="dawnbreaker:backup_guardian_save",
            name="天光现世救援光环备选",
            archetype="sustain_save_aura",
            souvenir_triggers=("Pulsar Explosion", "Nishai Totem"),
            key_items=("Aghanim's Scepter", "Arcanist's Armor", "Paladin Sword", "Apex", "Watcher's Gaze"),
            key_components=("Quickening Charm", "Vanguard", "Force Staff"),
            alternatives=("Ristul's Devotion", "Guardian Greaves", "Wind Waker", "Spell Prism"),
            skill_focus=("Solar Guardian", "Luminosity", "Celestial Hammer", "Starbreaker"),
            pivot_conditions=(
                "全队回复救援吃紧，优先强化天光现世与治疗增幅",
                "物理暴击件迟迟未见时转团队光环与续航装",
            ),
        ),
    ),
    "void-spirit": _HeroSpec(
        roles=("single_target", "waveclear"),
        primary=_RouteSpec(
            route_id="void-spirit:primary_astral_hybrid",
            name="太虚异化混伤主线",
            archetype="melee_hybrid_burst",
            souvenir_triggers=("Dimensional Blade", "Reverberating Gloves", "Xin's Flame"),
            key_items=("Trident", "Aghanim's Shard", "Daedalus", "Aghanim's Scepter", "Treads of Ermacor"),
            key_components=("Kaya", "Crystalys", "Quickening Charm"),
            alternatives=("Moon Shard", "Satanic", "Parasma", "Slippers of the Abyss"),
            skill_focus=("Astral Step", "Dissimilate", "Resonant Pulse", "Aether Remnant"),
            pivot_conditions=(
                "连续两次不同商店未见太虚混伤或暴击主件",
                "开局确认护盾冷却/自保纪念品（如 Aether Echoes、Rift Aid Kit、Nishai Totem）",
            ),
        ),
        backup=_RouteSpec(
            route_id="void-spirit:backup_pulse_cdr",
            name="共鸣脉冲冷却自保备选",
            archetype="spell_cdr_survivability",
            souvenir_triggers=("Aether Echoes", "Rift Aid Kit", "Nishai Totem"),
            key_items=("Octarine Core", "Satanic", "Parasma", "Apex", "Vindicator's Axe"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Spell Prism", "Wind Waker", "Black King Bar", "Trident"),
            skill_focus=("Resonant Pulse", "Aether Remnant", "Dissimilate", "Astral Step"),
            pivot_conditions=(
                "高频拉扯与护盾循环比纯暴击更稳妥",
                "商店优先出现冷却缩减与吸血续航组件",
            ),
        ),
    ),
    "ursa": _HeroSpec(
        roles=("single_target", "frontline"),
        primary=_RouteSpec(
            route_id="ursa:primary_swipes_burst",
            name="怒意狂击单体爆发主线",
            archetype="melee_boss_slayer",
            souvenir_triggers=("Bear Scout's Sash", "Sharp Shredders", "Yurnero's Katana"),
            key_items=("Daedalus", "Aghanim's Shard", "Satanic", "Aghanim's Scepter", "Treads of Ermacor"),
            key_components=("Crystalys", "Morbid Mask", "Sabatons of Mordiggian"),
            alternatives=("Watcher's Gaze", "Vindicator's Axe", "Black King Bar", "Apex"),
            skill_focus=("Fury Swipes", "Overpower", "Enrage", "Earthshock"),
            pivot_conditions=(
                "连续两次不同商店未见单体爆发与吸血核心件",
                "开局确认清杂/机动纪念品（如 Rampage Paws、Dirty Claws、Fishing Pole）",
            ),
        ),
        backup=_RouteSpec(
            route_id="ursa:backup_cleave_mobility",
            name="狂战清杂机动备选",
            archetype="melee_cleave_mobility",
            souvenir_triggers=("Rampage Paws", "Dirty Claws", "Fishing Pole", "Aziyog Scythe"),
            key_items=("Battle Fury", "Swift Blink", "Vindicator's Axe", "Penta-Edged Sword", "Apex"),
            key_components=("Battle Fury", "Blink Dagger", "Crystalys"),
            alternatives=("Satanic", "Treads of Ermacor", "Watcher's Gaze", "Black King Bar"),
            skill_focus=("Earthshock", "Overpower", "Fury Swipes", "Enrage"),
            pivot_conditions=(
                "队伍清杂能力偏弱，需要先补分裂与机动切入",
                "核心单体暴击装延迟到货时先做过渡清杂装",
            ),
        ),
    ),
    "invoker": _HeroSpec(
        roles=("waveclear", "single_target"),
        primary=_RouteSpec(
            route_id="invoker:primary_spell_cdr",
            name="冷却法术连招主线",
            archetype="spell_combo_cdr",
            souvenir_triggers=("Gaster's Focusing Lens", "Buluphont's Aureal Halo", "Gorgon's Gem"),
            key_items=("Aghanim's Shard", "Octarine Core", "Aghanim's Scepter", "Trident", "Spell Prism"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Wind Waker", "Timeless Relic", "Force Boots", "Black King Bar"),
            skill_focus=("Exort", "Wex", "Quas"),
            pivot_conditions=(
                "连续两次不同商店未见冷却核心与法术主件",
                "开局确认控场/团队功能纪念品（如 Tarak's Triune Orb、Sol Apex Mirror、Sadron's Fourfold Splinter）",
            ),
        ),
        backup=_RouteSpec(
            route_id="invoker:backup_control_utility",
            name="控场风杖功能备选",
            archetype="spell_control_utility",
            souvenir_triggers=("Tarak's Triune Orb", "Sol Apex Mirror", "Sadron's Fourfold Splinter"),
            key_items=("Wind Waker", "Timeless Relic", "Force Boots", "Ristul's Devotion", "Spell Prism"),
            key_components=("Quickening Charm", "Force Staff", "Kaya"),
            alternatives=("Octarine Core", "Trident", "Arcanist's Armor", "Aghanim's Scepter"),
            skill_focus=("Wex", "Quas", "Exort"),
            pivot_conditions=(
                "高压房间需要更长控制时间与强机动自保",
                "法系爆发件缺席时转为吹风拉扯与团队功能位",
            ),
        ),
    ),
    "marci": _HeroSpec(
        roles=("single_target", "frontline", "sustain_save"),
        primary=_RouteSpec(
            route_id="marci:primary_unleash_burst",
            name="怒拳破单体爆发主线",
            archetype="melee_burst_sustain",
            souvenir_triggers=("Tempest Wraps", "Springstep Boots", "Snowball from Cobalt"),
            key_items=("Daedalus", "Aghanim's Scepter", "Aghanim's Shard", "Satanic", "Sabatons of Mordiggian"),
            key_components=("Crystalys", "Morbid Mask", "Sabatons of Mordiggian"),
            alternatives=("Apex", "Penta-Edged Sword", "Black King Bar", "Ristul's Devotion"),
            skill_focus=("Unleash", "Rebound", "Bodyguard", "Dispose"),
            pivot_conditions=(
                "连续两次不同商店未见物理爆发与吸血核心",
                "开局确认护卫承伤纪念品（如 Royal Escort Sash、Porter's Gauntlets、Counter Helix）",
            ),
        ),
        backup=_RouteSpec(
            route_id="marci:backup_bodyguard_frontline",
            name="护卫承伤光环备选",
            archetype="frontline_aura_save",
            souvenir_triggers=("Royal Escort Sash", "Porter's Gauntlets", "Counter Helix"),
            key_items=("Ristul's Devotion", "Assault Cuirass", "Arcanist's Armor", "Giant's Ring", "Overwhelming Blink"),
            key_components=("Vanguard", "Blink Dagger", "Sabatons of Mordiggian"),
            alternatives=("Satanic", "Aghanim's Scepter", "Apex", "Wind Waker"),
            skill_focus=("Bodyguard", "Rebound", "Dispose", "Unleash"),
            pivot_conditions=(
                "团队缺前排承伤与护卫保核能力",
                "暴击件不顺时转向护甲光环与先手控场",
            ),
        ),
    ),
    "kez": _HeroSpec(
        roles=("single_target", "waveclear"),
        primary=_RouteSpec(
            route_id="kez:primary_katana_crit",
            name="回声斩暴击吸血主线",
            archetype="melee_crit_carry",
            souvenir_triggers=("Resonant Uchigatana", "Yurnero's Katana", "Kraw's Old Faithful"),
            key_items=("Daedalus", "Satanic", "Watcher's Gaze", "Aghanim's Shard", "Treads of Ermacor"),
            key_components=("Crystalys", "Morbid Mask", "Sabatons of Mordiggian"),
            alternatives=("Trident", "Vindicator's Axe", "Apex", "Black King Bar"),
            skill_focus=("Echo Slash", "Kazurai Katana", "Raptor Dance", "Grappling Claw"),
            pivot_conditions=(
                "连续两次不同商店未见大炮/撒旦物理主件",
                "开局确认切姿机动纪念品（如 Shadowhawk's Charm、Adept's Talon、Side Gunner）",
            ),
        ),
        backup=_RouteSpec(
            route_id="kez:backup_stance_mobility",
            name="切姿机动爆发备选",
            archetype="melee_mobility_hybrid",
            souvenir_triggers=("Shadowhawk's Charm", "Adept's Talon", "Side Gunner", "Snowball from Cobalt"),
            key_items=("Trident", "Swift Blink", "Apex", "Vindicator's Axe", "Penta-Edged Sword"),
            key_components=("Kaya", "Blink Dagger", "Crystalys"),
            alternatives=("Watcher's Gaze", "Satanic", "Treads of Ermacor", "Black King Bar"),
            skill_focus=("Grappling Claw", "Echo Slash", "Raptor Dance", "Kazurai Katana"),
            pivot_conditions=(
                "需要更高切入机动性与混伤属性平滑过渡",
                "常规物理吸血件连续未刷出时优先合成机动爆发件",
            ),
        ),
    ),
    "mirana": _HeroSpec(
        roles=("single_target", "waveclear"),
        primary=_RouteSpec(
            route_id="mirana:primary_leap_ranged",
            name="跳跃攻速远程主线",
            archetype="ranged_attack_speed",
            souvenir_triggers=("Sunburst Quiver", "Gatling Core", "Moonlit Fletching"),
            key_items=("Daedalus", "Hydra's Breath", "Mjollnir", "Ballista", "Satanic"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Treads of Ermacor", "Apex", "Vindicator's Axe", "Black King Bar"),
            skill_focus=("Leap", "Starstorm", "Solar Flare", "Sacred Arrow"),
            pivot_conditions=(
                "连续两次不同商店未见物理远程核心件",
                "开局确认星落/游走纪念品（如 Starcaller's Sight、Moonstrider Saddle、Nightsilver Glaive）",
            ),
        ),
        backup=_RouteSpec(
            route_id="mirana:backup_starstorm_hybrid",
            name="群星风暴混伤清杂备选",
            archetype="hybrid_spell_waveclear",
            souvenir_triggers=("Starcaller's Sight", "Moonstrider Saddle", "Nightsilver Glaive"),
            key_items=("Trident", "Aghanim's Shard", "Treads of Ermacor", "Apex", "Timeless Relic"),
            key_components=("Kaya", "Quickening Charm", "Dragon Lance"),
            alternatives=("Ballista", "Satanic", "Wind Waker", "Spell Prism"),
            skill_focus=("Starstorm", "Sacred Arrow", "Leap", "Solar Flare"),
            pivot_conditions=(
                "远程物理大件卡手，转为群星风暴清杂与三叉戟混伤",
                "需要高频跳箭拉扯与控制支援队友",
            ),
        ),
    ),
    "dazzle": _HeroSpec(
        roles=("sustain_save", "waveclear"),
        primary=_RouteSpec(
            route_id="dazzle:primary_grave_cdr",
            name="薄葬减冷却救援主线",
            archetype="sustain_save_cdr",
            souvenir_triggers=("Hexbloom Orchid", "Dezun Charm", "Keen Beacon", "Fundamental Threads"),
            key_items=("Octarine Core", "Aghanim's Scepter", "Spell Prism", "Guardian Greaves", "Wind Waker"),
            key_components=("Quickening Charm", "Octarine Core", "Force Staff"),
            alternatives=("Aghanim's Shard", "Arcanist's Armor", "Force Boots", "Wand of the Brine"),
            skill_focus=("Shadow Wave", "Shallow Grave", "Poison Touch", "Nothl Projection"),
            pivot_conditions=(
                "连续两次不同商店未见冷却核心与回复主件",
                "开局确认暗影波/混伤纪念品（如 Gravedigger's Cloak、Nothl Sigil、Frogling Bell）",
            ),
        ),
        backup=_RouteSpec(
            route_id="dazzle:backup_wave_hybrid",
            name="暗影波混伤功能备选",
            archetype="hybrid_support_waveclear",
            souvenir_triggers=("Gravedigger's Cloak", "Nothl Sigil", "Frogling Bell", "Staff of the Scion"),
            key_items=("Trident", "Arcanist's Armor", "Force Boots", "Daedalus", "Watcher's Gaze"),
            key_components=("Kaya", "Crystalys", "Force Staff"),
            alternatives=("Treads of Ermacor", "Wind Waker", "Spell Prism", "Aghanim's Shard"),
            skill_focus=("Poison Touch", "Shadow Wave", "Nothl Projection", "Shallow Grave"),
            pivot_conditions=(
                "队友已覆盖卫士胫甲等光环且队伍需要补充输出与机动救援",
                "冷却法核件缺席时转向混伤功能路线",
            ),
        ),
    ),
    "arc-warden": _HeroSpec(
        roles=("single_target", "waveclear"),
        primary=_RouteSpec(
            route_id="arc-warden:primary_tempest_ranged",
            name="风暴双雄远程输出主线",
            archetype="ranged_clone_carry",
            souvenir_triggers=("Double Bubble", "Attunement Core", "Gatling Core"),
            key_items=("Daedalus", "Hydra's Breath", "Mjollnir", "Ballista", "Watcher's Gaze"),
            key_components=("Dragon Lance", "Enchanted Quiver", "Maelstrom"),
            alternatives=("Satanic", "Moon Shard", "Paladin Sword", "Aghanim's Shard"),
            skill_focus=("Magnetic Field", "Tempest Double", "Spark Wraith", "Flux"),
            pivot_conditions=(
                "连续两次不同商店未见物理远程核心件",
                "开局确认幽魂/法系清杂纪念品（如 Blastfire Wraith、Flux Capacitor、Keen Beacon）",
            ),
        ),
        backup=_RouteSpec(
            route_id="arc-warden:backup_wraith_caster",
            name="闪光幽魂法术清杂备选",
            archetype="spell_zone_waveclear",
            souvenir_triggers=("Blastfire Wraith", "Flux Capacitor", "Keen Beacon", "Snowball from Cobalt"),
            key_items=("Trident", "Aghanim's Shard", "Satanic", "Paladin Sword", "Moon Shard"),
            key_components=("Kaya", "Quickening Charm", "Maelstrom"),
            alternatives=("Octarine Core", "Spell Prism", "Ballista", "Wind Waker"),
            skill_focus=("Spark Wraith", "Flux", "Tempest Double", "Magnetic Field"),
            pivot_conditions=(
                "物理远程件刷出缓慢，先用双倍幽魂阵地清杂过渡",
                "利用分身放大技能频率与回复效果",
            ),
        ),
    ),
    "largo": _HeroSpec(
        roles=("sustain_save", "frontline", "waveclear"),
        primary=_RouteSpec(
            route_id="largo:primary_rhapsody_aura",
            name="团队光环回复主线",
            archetype="sustain_aura_frontline",
            souvenir_triggers=("Stomping Metronome", "Swan Song Score", "Circlet of the Omniscience"),
            key_items=("Aghanim's Scepter", "Aghanim's Shard", "Ristul's Devotion", "Guardian Greaves", "Kaya and Sange"),
            key_components=("Kaya", "Sange", "Quickening Charm"),
            alternatives=("Wind Waker", "Arcanist's Armor", "Vermillion Robe", "Timeless Relic"),
            skill_focus=("Amphibian Rhapsody", "Frogstomp", "Croak of Genius", "Catchy Lick"),
            pivot_conditions=(
                "连续两次不同商店未见光环与续航主件",
                "开局确认防御自保纪念品（如 Frogling Flippers、Bottomless Gullet、Fundamental Threads）",
            ),
        ),
        backup=_RouteSpec(
            route_id="largo:backup_defensive_save",
            name="救援防御功能备选",
            archetype="defensive_save_utility",
            souvenir_triggers=("Frogling Flippers", "Bottomless Gullet", "Fundamental Threads", "Nishai Totem"),
            key_items=("Arcanist's Armor", "Wind Waker", "Trickster Cloak", "Assault Cuirass", "Timeless Relic"),
            key_components=("Quickening Charm", "Force Staff", "Vanguard"),
            alternatives=("Vermillion Robe", "Ristul's Devotion", "Force Boots", "Spell Prism"),
            skill_focus=("Catchy Lick", "Croak of Genius", "Amphibian Rhapsody", "Frogstomp"),
            pivot_conditions=(
                "队友已确认卫士胫甲或奉献光环，转为吹风拉扯与护甲防御",
                "高压房间需要更强的单体救援与自身生存",
            ),
        ),
    ),
    "techies": _HeroSpec(
        roles=("waveclear", "sustain_save"),
        primary=_RouteSpec(
            route_id="techies:primary_mines_cdr",
            name="雷区冷却清杂主线",
            archetype="spell_mines_waveclear",
            souvenir_triggers=("Cluster Charge", "Bombastic Ordnance", "Keen Beacon"),
            key_items=("Octarine Core", "Wind Waker", "Trident", "Spell Prism", "Aghanim's Scepter"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Aghanim's Shard", "Timeless Relic", "Trickster Cloak", "Force Boots"),
            skill_focus=("Proximity Mines", "Sticky Bomb", "Blast Off!", "Reactive Tazer"),
            pivot_conditions=(
                "连续两次不同商店未见冷却核心与三叉戟主件",
                "开局确认控场救援纪念品（如 Spare Coil、Medic Spring、Voodoo Staff）",
            ),
        ),
        backup=_RouteSpec(
            route_id="techies:backup_tazer_utility",
            name="电击控场救援备选",
            archetype="utility_save_control",
            souvenir_triggers=("Spare Coil", "Medic Spring", "Voodoo Staff"),
            key_items=("Arcanist's Armor", "Wand of the Brine", "Timeless Relic", "Trickster Cloak", "Aghanim's Shard"),
            key_components=("Quickening Charm", "Force Staff", "Kaya"),
            alternatives=("Wind Waker", "Spell Prism", "Octarine Core", "Boots of Bearing"),
            skill_focus=("Reactive Tazer", "Sticky Bomb", "Proximity Mines", "Blast Off!"),
            pivot_conditions=(
                "团队缺控制与解危手段，转向电击魔晶与水元素法杖救援",
                "爆发法核件缺席时先补功能与保命装",
            ),
        ),
    ),
    "keeper-of-the-light": _HeroSpec(
        roles=("sustain_save", "waveclear"),
        primary=_RouteSpec(
            route_id="keeper-of-the-light:primary_chakra_cdr",
            name="查克拉冷却冲击波主线",
            archetype="spell_waveclear_cdr",
            souvenir_triggers=("Wizard's Staff", "Keen Beacon", "Voodoo Staff"),
            key_items=("Aghanim's Shard", "Octarine Core", "Wind Waker", "Aghanim's Scepter", "Spell Prism"),
            key_components=("Quickening Charm", "Octarine Core", "Kaya"),
            alternatives=("Trident", "Telescope", "Force Boots", "Timeless Relic"),
            skill_focus=("Illuminate", "Chakra Magic", "Spirit Form", "Blinding Light"),
            pivot_conditions=(
                "连续两次不同商店未见冷却核心与法核主件",
                "开局确认团队光环/续航纪念品（如 Prayer Beads、Celestial Saddle、Sanctified Shroud）",
            ),
        ),
        backup=_RouteSpec(
            route_id="keeper-of-the-light:backup_aura_sustain",
            name="团队光环续航备选",
            archetype="sustain_aura_support",
            souvenir_triggers=("Prayer Beads", "Celestial Saddle", "Sanctified Shroud"),
            key_items=("Boots of Bearing", "Arcanist's Armor", "Ristul's Devotion", "Telescope", "Trident"),
            key_components=("Quickening Charm", "Force Staff", "Kaya"),
            alternatives=("Wind Waker", "Spell Prism", "Guardian Greaves", "Aghanim's Shard"),
            skill_focus=("Chakra Magic", "Blinding Light", "Illuminate", "Spirit Form"),
            pivot_conditions=(
                "队伍缺少团队光环与回复救援，优先承担功能光环位",
                "队友已确认同类光环时改为望远镜与风杖保命",
            ),
        ),
    ),
    "oracle": _HeroSpec(
        roles=("sustain_save", "waveclear"),
        primary=_RouteSpec(
            route_id="oracle:primary_promise_save",
            name="虚妄之诺冷却救援主线",
            archetype="sustain_save_cdr",
            souvenir_triggers=("False Prophet's Manuscripts", "Fatespinner's Threads", "Wheel of Fortune"),
            key_items=("Aghanim's Shard", "Octarine Core", "Wind Waker", "Guardian Greaves", "Spell Prism"),
            key_components=("Quickening Charm", "Octarine Core", "Force Staff"),
            alternatives=("Aghanim's Scepter", "Trickster Cloak", "Arcanist's Armor", "Wand of the Brine"),
            skill_focus=("Purifying Flames", "False Promise", "Fortune's End", "Fate's Edict"),
            pivot_conditions=(
                "连续两次不同商店未见核心冷却或治疗装",
                "开局确认涤罪法系清杂纪念品（如 Flameweaver's Spark、Keen Beacon）",
            ),
        ),
        backup=_RouteSpec(
            route_id="oracle:backup_flames_caster",
            name="涤罪之焰法系清杂备选",
            archetype="spell_burst_utility",
            souvenir_triggers=("Flameweaver's Spark", "Keen Beacon"),
            key_items=("Aghanim's Scepter", "Telescope", "Trident", "Arcanist's Armor", "Timeless Relic"),
            key_components=("Kaya", "Quickening Charm", "Force Staff"),
            alternatives=("Apex", "Trickster Cloak", "Wind Waker", "Spell Prism"),
            skill_focus=("Fortune's End", "Purifying Flames", "Fate's Edict", "False Promise"),
            pivot_conditions=(
                "队友已确认治疗光环鞋且队伍缺清杂输出",
                "商店优先刷出法系属性件而非纯辅助装",
            ),
        ),
    ),
}


@lru_cache(maxsize=1)
def _load_hero_metadata() -> dict[str, tuple[str, str]]:
    raw = json.loads(_HEROES_PATH.read_text("utf8"))
    return {hero_id: (entry[0], entry[1]) for hero_id, entry in raw.items()}


@lru_cache(maxsize=1)
def _load_default_snapshot() -> dict[str, Any]:
    return json.loads(_SEED_PATH.read_text("utf8"))


def _merge_ordered(preferred: Sequence[str], extras: Iterable[str], *, limit: int | None = None) -> tuple[str, ...]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in (*preferred, *extras):
        if not isinstance(item, str) or not item.strip():
            continue
        cleaned = item.strip()
        key = _norm_key(cleaned)
        if key not in seen:
            seen.add(key)
            merged.append(cleaned)
            if limit is not None and len(merged) >= limit:
                break
    return tuple(merged)


def _hydrate_souvenirs(spec_triggers: tuple[str, ...], available: set[str]) -> tuple[str, ...]:
    if not available:
        return spec_triggers
    available_norm = {_norm_key(s) for s in available}
    present = [s for s in spec_triggers if _norm_key(s) in available_norm]
    missing = [s for s in spec_triggers if _norm_key(s) not in available_norm]
    return tuple(present + missing)


def _hydrate_skills(spec_skills: tuple[str, ...], ms_skills: Sequence[str]) -> tuple[str, ...]:
    unique_ms = list(dict.fromkeys(s.strip() for s in ms_skills if isinstance(s, str) and s.strip()))
    if not unique_ms:
        return spec_skills
    ms_norm = {_norm_key(s): s for s in unique_ms}
    ordered: list[str] = []
    seen: set[str] = set()
    for skill in spec_skills:
        nk = _norm_key(skill)
        canonical = ms_norm.get(nk, skill)
        if nk not in seen:
            seen.add(nk)
            ordered.append(canonical)
    for skill in unique_ms:
        nk = _norm_key(skill)
        if nk not in seen:
            seen.add(nk)
            ordered.append(skill)
    return tuple(ordered)


def _check_date_or_patch_mismatch(ms: Mapping[str, Any], dp: Mapping[str, Any]) -> str | None:
    ms_patch = ms.get("patch")
    dp_patch = dp.get("patch")
    if ms_patch and dp_patch and str(ms_patch).strip() != str(dp_patch).strip():
        return f"双站补丁版本不一致（MS: {ms_patch} / DCP: {dp_patch}），跨站推荐按降级参考处理"

    ms_date_raw = str(ms.get("date", "")).strip()
    dp_date_raw = str(dp.get("date", "")).strip()
    if ms_date_raw and dp_date_raw:
        try:
            ms_dt = parse_provider_date("ms", ms_date_raw)
            dp_dt = parse_provider_date("dp", dp_date_raw)
            if abs((ms_dt.date() - dp_dt.date()).days) > MAX_DATE_SKEW_DAYS:
                return f"双站统计日期跨度较大（MS: {ms_date_raw} / DCP: {dp_date_raw}），跨站优先级按降级处理"
        except (ValueError, TypeError):
            return f"双站日期格式无法比对（MS: {ms_date_raw} / DCP: {dp_date_raw}），请人工核对补丁时效"
    return None


def _missing_recipes_for_items(items: Sequence[str], graph: RecipeGraph) -> tuple[str, ...]:
    missing: list[str] = []
    seen: set[str] = set()
    for item in items:
        nk = _norm_key(item)
        if nk in seen:
            continue
        seen.add(nk)
        if graph.resolve_id(item) not in graph.direct_purchases and not graph.routes_for(item):
            missing.append(item)
    return tuple(missing)


def _build_profile_for_hero(
    hero_id: str,
    name_zh: str,
    name_en: str,
    hero_snapshot: Mapping[str, Any] | None,
    recipe_graph: RecipeGraph,
) -> HeroProfile:
    spec = _HERO_SPECS[hero_id]
    notes: list[str] = []
    evidence: list[str] = []

    if not hero_snapshot or not isinstance(hero_snapshot, Mapping):
        notes.append("快照缺少该英雄的实时统计条目，已退回内置模板路线")
        evidence.append("Built-in template (no live snapshot)")
        ms_items: list[str] = []
        dp_items: list[str] = []
        available_starts: set[str] = set()
        ms_skills: list[str] = []
    else:
        ms = hero_snapshot.get("ms") if isinstance(hero_snapshot.get("ms"), Mapping) else {}
        dp = hero_snapshot.get("dp") if isinstance(hero_snapshot.get("dp"), Mapping) else {}

        ms_date = str(ms.get("date", "unknown")).strip() or "unknown"
        dp_date = str(dp.get("date", "unknown")).strip() or "unknown"
        ms_sample = ms.get("sample")
        dp_sample = dp.get("sample")

        if ms:
            evidence.append(f"MidwayStats {ms_date} ({ms_sample} runs)")
        if dp:
            evidence.append(f"DotaCounterPick {dp_date} ({dp_sample} runs)")
        if not evidence:
            evidence.append("Built-in template (empty snapshot entry)")

        if isinstance(ms_sample, (int, float)) and not isinstance(ms_sample, bool) and ms_sample < LOW_SAMPLE_THRESHOLD:
            notes.append(
                f"MidwayStats 样本偏少（{int(ms_sample)} 局 < {LOW_SAMPLE_THRESHOLD}），主备路线排序仅作参考"
            )
        if isinstance(dp_sample, (int, float)) and not isinstance(dp_sample, bool) and dp_sample < LOW_SAMPLE_THRESHOLD:
            notes.append(
                f"DotaCounterPick 样本偏少（{int(dp_sample)} 局 < {LOW_SAMPLE_THRESHOLD}），备选排序仅作参考"
            )

        mismatch_note = _check_date_or_patch_mismatch(ms, dp)
        if mismatch_note:
            notes.append(mismatch_note)

        ms_items_map = ms.get("items") if isinstance(ms.get("items"), Mapping) else {}
        dp_items_map = dp.get("items") if isinstance(dp.get("items"), Mapping) else {}
        ms_items = list(ms_items_map.keys())
        dp_items = list(dp_items_map.keys())

        if ms_items and dp_items:
            overlap = {_norm_key(x) for x in ms_items} & {_norm_key(x) for x in dp_items}
            if not overlap:
                notes.append("双站收录的热门装备无重合条目，请优先结合局内商店组件与纪念品决定路线")

        ms_start_raw = ms.get("start")
        dp_start_raw = dp.get("start")
        available_starts = set()
        if isinstance(ms_start_raw, Mapping):
            available_starts.update(str(k) for k in ms_start_raw.keys())
        elif isinstance(ms_start_raw, Sequence) and not isinstance(ms_start_raw, str):
            available_starts.update(str(k) for k in ms_start_raw)
        if isinstance(dp_start_raw, Sequence) and not isinstance(dp_start_raw, str):
            available_starts.update(str(k) for k in dp_start_raw)
        elif isinstance(dp_start_raw, Mapping):
            available_starts.update(str(k) for k in dp_start_raw.keys())

        ms_skills_raw = ms.get("skills")
        ms_skills = (
            list(ms_skills_raw)
            if isinstance(ms_skills_raw, Sequence) and not isinstance(ms_skills_raw, str)
            else []
        )

    evidence_tuple = tuple(evidence)

    # Hydrate primary route from template + MidwayStats/DCP top items
    primary_key_items = _merge_ordered(spec.primary.key_items, ms_items, limit=6)
    primary_key_norm = {_norm_key(x) for x in primary_key_items}
    primary_alts = _merge_ordered(
        tuple(x for x in spec.primary.alternatives if _norm_key(x) not in primary_key_norm),
        (x for x in (*ms_items, *dp_items) if _norm_key(x) not in primary_key_norm),
        limit=5,
    )
    primary_route = BuildRoute(
        route_id=spec.primary.route_id,
        name=spec.primary.name,
        archetype=spec.primary.archetype,
        souvenir_triggers=_hydrate_souvenirs(spec.primary.souvenir_triggers, available_starts),
        key_items=primary_key_items,
        key_components=spec.primary.key_components,
        alternatives=primary_alts,
        skill_focus=_hydrate_skills(spec.primary.skill_focus, ms_skills),
        pivot_conditions=spec.primary.pivot_conditions,
        evidence_sources=evidence_tuple,
    )

    # Hydrate backup route from template + DCP/secondary items
    backup_key_items = _merge_ordered(spec.backup.key_items, dp_items, limit=6)
    backup_key_norm = {_norm_key(x) for x in backup_key_items}
    backup_alts = _merge_ordered(
        tuple(x for x in spec.backup.alternatives if _norm_key(x) not in backup_key_norm),
        (x for x in (*dp_items, *ms_items) if _norm_key(x) not in backup_key_norm),
        limit=5,
    )
    backup_route = BuildRoute(
        route_id=spec.backup.route_id,
        name=spec.backup.name,
        archetype=spec.backup.archetype,
        souvenir_triggers=_hydrate_souvenirs(spec.backup.souvenir_triggers, available_starts),
        key_items=backup_key_items,
        key_components=spec.backup.key_components,
        alternatives=backup_alts,
        skill_focus=_hydrate_skills(spec.backup.skill_focus, ms_skills),
        pivot_conditions=spec.backup.pivot_conditions,
        evidence_sources=evidence_tuple,
    )

    missing_recipes = _missing_recipes_for_items(
        (*primary_route.key_items, *backup_route.key_items), recipe_graph
    )
    if missing_recipes:
        sample_names = "、".join(missing_recipes[:4])
        suffix = f" 等 {len(missing_recipes)} 件" if len(missing_recipes) > 4 else ""
        notes.append(f"部分关键成装缺少结构化配方覆盖（{sample_names}{suffix}），合成路径需结合局内商店核对")

    return HeroProfile(
        hero_id=hero_id,
        name_zh=name_zh,
        name_en=name_en,
        roles=spec.roles,
        primary_route=primary_route,
        backup_route=backup_route,
        degradation_notes=tuple(notes),
    )


def build_hero_catalog(
    snapshot: Mapping[str, Any] | None = None,
    *,
    recipe_graph: RecipeGraph | None = None,
) -> dict[str, HeroProfile]:
    """Build multi-role HeroProfile templates for all 31 heroes hydrated from snapshot (or seed.json)."""
    hero_meta = _load_hero_metadata()
    active_snapshot = _load_default_snapshot() if snapshot is None else snapshot
    heroes_blob = active_snapshot.get("heroes") if isinstance(active_snapshot, Mapping) else {}
    if not isinstance(heroes_blob, Mapping):
        heroes_blob = {}
    graph = default_recipe_graph() if recipe_graph is None else recipe_graph

    catalog: dict[str, HeroProfile] = {}
    for hero_id, (name_zh, name_en) in hero_meta.items():
        catalog[hero_id] = _build_profile_for_hero(
            hero_id=hero_id,
            name_zh=name_zh,
            name_en=name_en,
            hero_snapshot=heroes_blob.get(hero_id),
            recipe_graph=graph,
        )
    return catalog


def get_hero_profile(
    hero_id: str,
    snapshot: Mapping[str, Any] | None = None,
    *,
    catalog: Mapping[str, HeroProfile] | None = None,
    recipe_graph: RecipeGraph | None = None,
) -> HeroProfile:
    """Return the HeroProfile for a single hero_id."""
    key = _validate_non_empty_str(hero_id, "hero_id").strip().lower()
    if catalog is not None:
        if key not in catalog:
            raise KeyError(f"Unknown hero_id: {hero_id!r}")
        return catalog[key]

    hero_meta = _load_hero_metadata()
    if key not in hero_meta:
        raise KeyError(f"Unknown hero_id: {hero_id!r}")

    active_snapshot = _load_default_snapshot() if snapshot is None else snapshot
    heroes_blob = active_snapshot.get("heroes") if isinstance(active_snapshot, Mapping) else {}
    if not isinstance(heroes_blob, Mapping):
        heroes_blob = {}
    graph = default_recipe_graph() if recipe_graph is None else recipe_graph
    name_zh, name_en = hero_meta[key]
    return _build_profile_for_hero(
        hero_id=key,
        name_zh=name_zh,
        name_en=name_en,
        hero_snapshot=heroes_blob.get(key),
        recipe_graph=graph,
    )


def evaluate_team(
    hero_id: str,
    teammates: Sequence[str] = (),
    *,
    allied_auras: Iterable[str] = (),
    catalog: Mapping[str, HeroProfile] | None = None,
) -> TeamAssessment:
    """Evaluate 4-role team coverage and confirmed team aura deduplication (v0.8 T23)."""
    active_catalog = build_hero_catalog() if catalog is None else catalog
    self_id = _validate_non_empty_str(hero_id, "hero_id").strip().lower()
    if self_id not in active_catalog:
        raise KeyError(f"Unknown hero_id: {hero_id!r}")

    cleaned_teammates: list[str] = []
    seen_members: set[str] = {self_id}
    for raw in teammates:
        if not isinstance(raw, str) or not raw.strip():
            continue
        mate_id = raw.strip().lower()
        if mate_id in seen_members:
            continue
        if mate_id not in active_catalog:
            raise KeyError(f"Unknown teammate hero_id: {raw!r}")
        seen_members.add(mate_id)
        cleaned_teammates.append(mate_id)

    if len(cleaned_teammates) > 3:
        raise ValueError("队友最多三位")

    known_members = (self_id, *cleaned_teammates)
    is_full_team = len(cleaned_teammates) == 3

    covered_set: set[str] = set()
    for member_id in known_members:
        covered_set.update(active_catalog[member_id].roles)

    covered_roles = tuple(role for role in TEAM_ROLES if role in covered_set)
    missing_roles = tuple(role for role in TEAM_ROLES if role not in covered_set)

    confirmed_aura_list: list[str] = []
    seen_auras: set[str] = set()
    for raw_aura in allied_auras:
        resolved = resolve_aura_item(raw_aura)
        if resolved is not None and resolved not in seen_auras:
            seen_auras.add(resolved)
            confirmed_aura_list.append(resolved)

    confirmed_auras = tuple(sorted(confirmed_aura_list))
    aura_penalties = {aura: AURA_DUPLICATE_PENALTY for aura in confirmed_auras}

    guidance: list[str] = []
    covered_labels = "、".join(ROLE_LABELS[r] for r in covered_roles)
    missing_labels = "、".join(ROLE_LABELS[r] for r in missing_roles)

    if not is_full_team:
        guidance.append(
            f"队伍未填满（已确认 {len(known_members)}/4 人），暂只提示当前分工，不假定缺少团队光环"
        )
        if covered_labels:
            guidance.append(f"当前已覆盖分工：{covered_labels}")
        if missing_labels:
            guidance.append(f"当前尚未确认的分工：{missing_labels}（待补全队友后再判断是否缺位）")
    else:
        if missing_roles:
            guidance.append(f"4 人阵容已确认，队伍缺少分工：{missing_labels}，建议在路线与装备上针对性补足")
        else:
            guidance.append("4 人阵容已覆盖全部四项分工（承伤前排、清杂、单体输出、回复/救援），可专注各自核心成长")

    if confirmed_auras:
        guidance.append(
            f"已确认队友持有团队光环：{', '.join(confirmed_auras)}，已降低重复出装价值"
        )

    return TeamAssessment(
        known_members=known_members,
        is_full_team=is_full_team,
        covered_roles=covered_roles,
        missing_roles=missing_roles,
        confirmed_auras=confirmed_auras,
        aura_penalties=aura_penalties,
        guidance=tuple(guidance),
    )


def select_route(
    profile: HeroProfile,
    *,
    confirmed_souvenir: str | None = None,
    distinct_shop_misses: int = 0,
    route_locked: bool = False,
    locked_route_id: str | None = None,
    owned_items: Iterable[str] = (),
    team_assessment: TeamAssessment | None = None,
    recipe_graph: RecipeGraph | None = None,
    patch_conflict: bool = False,
) -> DynamicRouteDecision:
    """Select active build route with souvenir triggers, 2-shop-miss pivot, and user lock rules (v0.8 T24)."""
    if not isinstance(profile, HeroProfile):
        raise TypeError(f"Expected HeroProfile, got {type(profile).__name__}")
    _validate_non_negative_int(distinct_shop_misses, "distinct_shop_misses")

    # Resolve locked route target when route_locked is active
    locked_route = profile.primary_route
    if route_locked and locked_route_id is not None:
        if locked_route_id == profile.primary_route.route_id:
            locked_route = profile.primary_route
        elif locked_route_id == profile.backup_route.route_id:
            locked_route = profile.backup_route
        else:
            raise ValueError(
                f"Unknown locked_route_id {locked_route_id!r} for hero {profile.hero_id!r}"
            )

    reasons: list[str] = []
    gaps: list[str] = list(profile.degradation_notes)

    souvenir_clean = (
        confirmed_souvenir.strip()
        if isinstance(confirmed_souvenir, str) and confirmed_souvenir.strip()
        else None
    )
    primary_triggers = {_souvenir_key(s) for s in profile.primary_route.souvenir_triggers}
    backup_triggers = {_souvenir_key(s) for s in profile.backup_route.souvenir_triggers}

    souvenir_matches_primary = False
    souvenir_matches_backup = False
    if souvenir_clean is not None:
        s_key = _souvenir_key(souvenir_clean)
        souvenir_matches_primary = s_key in primary_triggers
        souvenir_matches_backup = s_key in backup_triggers

    souvenir_favors_backup = souvenir_matches_backup and not souvenir_matches_primary

    # Evaluate shop miss signal (two-distinct-shop-misses rule)
    pivot_suggested = distinct_shop_misses >= 2
    if distinct_shop_misses == 1:
        reasons.append("仅 1 次商店未见核心主件，暂保持主线观察")

    # Apply lock vs dynamic switching rules
    if route_locked:
        active_route = locked_route
        switched_to_backup = False
        reasons.append("用户已锁定当前路线，不自动切换")
        if souvenir_clean is not None:
            if souvenir_favors_backup and active_route.route_id == profile.primary_route.route_id:
                reasons.append(
                    f"已确认纪念品 {souvenir_clean}（偏向备选路线 {profile.backup_route.name}），但因锁定保持当前路线并微调技能/目标"
                )
            else:
                reasons.append(
                    f"已确认开局纪念品 {souvenir_clean}，按当前锁定路线调整技能与终装顺序"
                )
        if pivot_suggested:
            alt_route = (
                profile.primary_route
                if active_route.route_id == profile.backup_route.route_id
                else profile.backup_route
            )
            reasons.append(
                f"已连续 {distinct_shop_misses} 次不同商店未见核心主件，提示可手动切换至另一路线：{alt_route.name}"
            )
    else:
        if souvenir_favors_backup:
            active_route = profile.backup_route
            switched_to_backup = True
            reasons.append(
                f"已确认开局纪念品 {souvenir_clean}，触发备选路线：{profile.backup_route.name}，同步调整技能与终装目标"
            )
            if pivot_suggested:
                reasons.append(
                    f"同时存在 {distinct_shop_misses} 次不同商店未见主线主件，维持备选路线推进"
                )
        elif pivot_suggested:
            active_route = profile.backup_route
            switched_to_backup = True
            if souvenir_clean is not None:
                reasons.append(f"已确认开局纪念品 {souvenir_clean}，但主线核心长期未出")
            reasons.append(
                f"连续 {distinct_shop_misses} 次不同商店未见核心主件，自动切换至备选路线：{profile.backup_route.name}"
            )
        else:
            active_route = profile.primary_route
            switched_to_backup = False
            if souvenir_clean is not None:
                if souvenir_matches_primary:
                    reasons.append(
                        f"已确认开局纪念品 {souvenir_clean}，契合主线 {profile.primary_route.name}，确认技能与终装优先级"
                    )
                else:
                    reasons.append(
                        f"已确认开局纪念品 {souvenir_clean}，暂保持主线 {profile.primary_route.name} 并按局内刷出灵活衔接"
                    )
            elif distinct_shop_misses == 0:
                reasons.append(f"当前保持主线路线：{profile.primary_route.name}")

    # Adjust skill order
    adjusted_skills = active_route.skill_focus

    # Adjust target items: exclude owned end-items, deprioritize confirmed allied auras
    owned_norm: set[str] = set()
    for item in owned_items:
        raw_id = item if isinstance(item, str) else getattr(item, "entity_id", None)
        if raw_id is None and isinstance(item, Mapping):
            raw_id = item.get("entity_id")
        if isinstance(raw_id, str) and raw_id.strip():
            owned_norm.add(_norm_key(raw_id))
    raw_targets = _merge_ordered(active_route.key_items, active_route.alternatives)
    remaining_targets = [item for item in raw_targets if _norm_key(item) not in owned_norm]

    penalized_norm: set[str] = set()
    penalized_names: list[str] = []
    if team_assessment is not None:
        for aura_name, penalty in team_assessment.aura_penalties.items():
            if penalty < 0:
                canonical = resolve_aura_item(aura_name) or aura_name
                penalized_norm.add(_norm_key(canonical))
        if team_assessment.is_full_team and team_assessment.missing_roles:
            missing_text = "、".join(ROLE_LABELS[r] for r in team_assessment.missing_roles)
            reasons.append(f"4 人队伍缺少分工（{missing_text}），选装时可兼顾补位")

    prioritized_targets: list[str] = []
    deprioritized_targets: list[str] = []
    for item in remaining_targets:
        canonical_aura = resolve_aura_item(item)
        item_aura_key = _norm_key(canonical_aura) if canonical_aura else _norm_key(item)
        if item_aura_key in penalized_norm:
            deprioritized_targets.append(item)
            penalized_names.append(canonical_aura or item)
        else:
            prioritized_targets.append(item)

    if penalized_names:
        unique_penalized = ", ".join(dict.fromkeys(penalized_names))
        reasons.append(f"队友已确认团队光环（{unique_penalized}），已下调对应重复光环装备优先级")

    adjusted_targets = tuple(prioritized_targets + deprioritized_targets)

    # Surface explicit gaps (patch conflict, missing recipes in provided graph)
    if patch_conflict:
        gaps.append("检测到补丁版本冲突，当前路线与推荐权重按降级保守处理，请以局内实测为准")

    if recipe_graph is not None:
        missing_active = _missing_recipes_for_items(active_route.key_items, recipe_graph)
        if missing_active:
            gaps.append(
                f"当前配方图缺少活跃路线关键成装配方：{', '.join(missing_active)}，仅可按成品直购或局内核对处理"
            )

    deduped_gaps = tuple(dict.fromkeys(gaps))

    return DynamicRouteDecision(
        hero_id=profile.hero_id,
        active_route=active_route,
        switched_to_backup=switched_to_backup,
        route_locked=route_locked,
        pivot_suggested=pivot_suggested,
        adjusted_skills=adjusted_skills,
        adjusted_targets=adjusted_targets,
        reasons=tuple(dict.fromkeys(reasons)),
        gaps=deduped_gaps,
    )


__all__ = [
    "TEAM_ROLES",
    "ROLE_LABELS",
    "TEAM_AURA_ITEMS",
    "LOW_SAMPLE_THRESHOLD",
    "AURA_DUPLICATE_PENALTY",
    "BuildRoute",
    "HeroProfile",
    "TeamAssessment",
    "DynamicRouteDecision",
    "resolve_aura_item",
    "build_hero_catalog",
    "get_hero_profile",
    "evaluate_team",
    "select_route",
]
