"""Quantity-aware recipe DAG, cycle detection, and shared-component evaluation (v0.7 T18)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from typing import AbstractSet, Any

_SEP_RE = re.compile(r"[\s\-]+")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")


def normalize_entity_id(entity_id: str) -> str:
    """Normalize an item/scroll identifier for alias-safe matching."""
    text = entity_id.strip().lower()
    text = _SEP_RE.sub("_", text)
    text = _MULTI_UNDERSCORE_RE.sub("_", text)
    return text.strip("_")


def _validate_non_empty_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _validate_non_negative_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    return value


def _get_field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass(frozen=True)
class RecipePart:
    """Single ingredient requirement with an explicit positive quantity."""

    entity_id: str
    quantity: int = 1

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.entity_id, "entity_id")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, int) or self.quantity < 1:
            raise ValueError(f"quantity must be an integer >= 1, got {self.quantity!r}")


@dataclass(frozen=True)
class Recipe:
    """A craft route producing `target_id` from `parts` and an optional `scroll_id`."""

    recipe_id: str
    target_id: str
    parts: tuple[RecipePart, ...]
    scroll_id: str | None = None
    route_name: str = "default"
    source: str | None = None
    patch: str | None = None
    reference_scroll_gold: int | None = None

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.recipe_id, "recipe_id")
        _validate_non_empty_str(self.target_id, "target_id")
        _validate_non_empty_str(self.route_name, "route_name")
        coerced_parts = tuple(self.parts)
        if not coerced_parts and self.scroll_id is None:
            raise ValueError("Recipe must specify at least one part or a scroll_id")
        for part in coerced_parts:
            if not isinstance(part, RecipePart):
                raise TypeError(f"Expected RecipePart, got {type(part).__name__}")
        object.__setattr__(self, "parts", coerced_parts)
        if self.scroll_id is not None:
            _validate_non_empty_str(self.scroll_id, "scroll_id")
        if self.reference_scroll_gold is not None:
            _validate_non_negative_int(self.reference_scroll_gold, "reference_scroll_gold")
            if self.scroll_id is None:
                raise ValueError("reference_scroll_gold requires a scroll_id")
        if (self.source is None) != (self.patch is None):
            raise ValueError("Recipe source and patch must be specified together")
        if self.source is not None:
            _validate_non_empty_str(self.source, "source")
            _validate_non_empty_str(self.patch, "patch")


@dataclass(frozen=True)
class OwnedUnit:
    """An owned item instance in player inventory (main, backpack, or stash)."""

    uid: str
    entity_id: str
    location: str = "main"

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.uid, "uid")
        _validate_non_empty_str(self.entity_id, "entity_id")
        _validate_non_empty_str(self.location, "location")


@dataclass(frozen=True)
class ShopUnit:
    """A shop shelf offer instance available for purchase."""

    slot_id: str
    entity_id: str
    price: int | None
    already_discounted: bool = False

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.slot_id, "slot_id")
        _validate_non_empty_str(self.entity_id, "entity_id")
        if self.price is not None:
            _validate_non_negative_int(self.price, "price")


@dataclass(frozen=True)
class CraftEvaluation:
    """Result of evaluating a single recipe route against inventory and shop offers."""

    recipe_id: str
    target_id: str
    route_name: str
    consumed_inventory_uids: tuple[str, ...]
    consumed_offer_slots: tuple[str, ...]
    missing_parts: tuple[RecipePart, ...]
    known_gold_cost: int
    has_unknown_price: bool
    craftable_now: bool
    notes: tuple[str, ...]


def extract_active_units(inventory: Sequence[Any]) -> tuple[OwnedUnit, ...]:
    """Extract active (non-stash) owned units from OwnedUnit, ItemInstance, or duck-typed records."""
    active: list[OwnedUnit] = []
    for raw in inventory:
        if isinstance(raw, OwnedUnit):
            unit = raw
        else:
            uid = _get_field(raw, "uid")
            entity_id = _get_field(raw, "entity_id")
            location = _get_field(raw, "location", "main")
            if location is None:
                location = "main"
            unit = OwnedUnit(uid=str(uid), entity_id=str(entity_id), location=str(location))
        if unit.location.strip().lower() == "stash":
            continue
        active.append(unit)
    return tuple(active)


def _extract_stashed_entity_ids(inventory: Sequence[Any]) -> set[str]:
    stashed: set[str] = set()
    for raw in inventory:
        location = _get_field(raw, "location", "main")
        if location is not None and str(location).strip().lower() == "stash":
            entity_id = _get_field(raw, "entity_id")
            if isinstance(entity_id, str) and entity_id.strip():
                stashed.add(entity_id)
    return stashed


def extract_shop_units(offers: Sequence[Any]) -> tuple[ShopUnit, ...]:
    """Extract ShopUnit instances from ShopUnit, Offer, or duck-typed records."""
    units: list[ShopUnit] = []
    for raw in offers:
        if isinstance(raw, ShopUnit):
            units.append(raw)
        else:
            slot_id = _get_field(raw, "slot_id")
            entity_id = _get_field(raw, "entity_id")
            price = _get_field(raw, "price")
            already_discounted = bool(_get_field(raw, "already_discounted", False))
            units.append(
                ShopUnit(
                    slot_id=str(slot_id),
                    entity_id=str(entity_id),
                    price=price,
                    already_discounted=already_discounted,
                )
            )
    return tuple(units)


class RecipeGraph:
    """DAG of quantity-aware recipes with alias resolution, cycle checks, and single-consumption."""

    def __init__(
        self,
        recipes: Iterable[Recipe] = (),
        *,
        aliases: Mapping[str, str] | None = None,
        direct_purchases: Iterable[str] = (),
    ) -> None:
        self._recipes: list[Recipe] = []
        self._recipe_ids: set[str] = set()
        self._aliases: dict[str, str] = {}
        self._by_target: dict[str, list[Recipe]] = {}
        if aliases:
            for alias, canonical in aliases.items():
                self.add_alias(alias, canonical)
        self.direct_purchases = frozenset(self.resolve_id(item) for item in direct_purchases)
        for recipe in recipes:
            self._append_recipe(recipe)
        self.validate()

    @property
    def recipes(self) -> tuple[Recipe, ...]:
        return tuple(self._recipes)

    @property
    def fingerprint(self) -> str:
        rows = [asdict(recipe) for recipe in self.recipes]
        for row in rows:
            # Reference prices never enter planning. Preserve archived catalog IDs.
            row.pop("reference_scroll_gold")
        payload = {"recipes": rows, "aliases": self._aliases}
        if self.direct_purchases:
            payload["direct_purchases"] = sorted(self.direct_purchases)
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]

    def add_alias(self, alias: str, canonical_id: str) -> None:
        norm_alias = normalize_entity_id(_validate_non_empty_str(alias, "alias"))
        norm_canonical = normalize_entity_id(_validate_non_empty_str(canonical_id, "canonical_id"))
        self._aliases[norm_alias] = norm_canonical
        if self._recipes:
            self._rebuild_target_index()

    def _rebuild_target_index(self) -> None:
        index: dict[str, list[Recipe]] = {}
        for recipe in self._recipes:
            index.setdefault(self.resolve_id(recipe.target_id), []).append(recipe)
        self._by_target = index

    def resolve_id(self, entity_id: str) -> str:
        norm = normalize_entity_id(entity_id)
        seen: set[str] = set()
        while norm in self._aliases and norm not in seen:
            seen.add(norm)
            norm = self._aliases[norm]
        return norm

    def _append_recipe(self, recipe: Recipe) -> str:
        if not isinstance(recipe, Recipe):
            raise TypeError(f"Expected Recipe, got {type(recipe).__name__}")
        if recipe.recipe_id in self._recipe_ids:
            raise ValueError(f"Duplicate recipe_id: {recipe.recipe_id!r}")
        canonical_target = self.resolve_id(recipe.target_id)
        if canonical_target in self.direct_purchases:
            raise ValueError(f"Craft target also marked as direct purchase: {recipe.target_id}")
        self._recipes.append(recipe)
        self._recipe_ids.add(recipe.recipe_id)
        self._by_target.setdefault(canonical_target, []).append(recipe)
        return canonical_target

    def add_recipe(self, recipe: Recipe) -> None:
        canonical_target = self._append_recipe(recipe)
        cycles = self.detect_cycles()
        if cycles:
            self._recipes.pop()
            self._recipe_ids.remove(recipe.recipe_id)
            bucket = self._by_target[canonical_target]
            bucket.pop()
            if not bucket:
                del self._by_target[canonical_target]
            cycle_str = " -> ".join(cycles[0])
            raise ValueError(f"Recipe dependency cycle detected: {cycle_str}")

    def routes_for(self, target_id: str) -> tuple[Recipe, ...]:
        canonical = self.resolve_id(target_id)
        return tuple(self._by_target.get(canonical, ()))

    def detect_cycles(self) -> list[tuple[str, ...]]:
        """Return all detected dependency cycles as exact node-path tuples."""
        adjacency: dict[str, list[str]] = {}
        nodes: list[str] = []
        node_set: set[str] = set()

        def _ensure_node(node: str) -> None:
            if node not in node_set:
                node_set.add(node)
                nodes.append(node)
                adjacency.setdefault(node, [])

        for recipe in self._recipes:
            src = self.resolve_id(recipe.target_id)
            _ensure_node(src)
            for part in recipe.parts:
                dst = self.resolve_id(part.entity_id)
                _ensure_node(dst)
                if dst not in adjacency[src]:
                    adjacency[src].append(dst)
            if recipe.scroll_id is not None:
                scroll = self.resolve_id(recipe.scroll_id)
                _ensure_node(scroll)
                if scroll not in adjacency[src]:
                    adjacency[src].append(scroll)

        # 0 = unvisited, 1 = visiting (on current DFS path), 2 = done
        color: dict[str, int] = {node: 0 for node in nodes}
        stack: list[str] = []
        stack_pos: dict[str, int] = {}
        cycles: list[tuple[str, ...]] = []
        seen_cycles: set[tuple[str, ...]] = set()

        def _dfs(node: str) -> None:
            color[node] = 1
            stack_pos[node] = len(stack)
            stack.append(node)
            for nxt in adjacency[node]:
                state = color[nxt]
                if state == 1:
                    cycle = tuple(stack[stack_pos[nxt] :] + [nxt])
                    if cycle not in seen_cycles:
                        seen_cycles.add(cycle)
                        cycles.append(cycle)
                elif state == 0:
                    _dfs(nxt)
            stack.pop()
            del stack_pos[node]
            color[node] = 2

        for node in nodes:
            if color[node] == 0:
                _dfs(node)

        return cycles

    def validate(self) -> None:
        """Validate graph acyclicity; raises ValueError with exact cycle path on failure."""
        cycles = self.detect_cycles()
        if cycles:
            cycle_str = " -> ".join(cycles[0])
            raise ValueError(f"Recipe dependency cycle detected: {cycle_str}")

    def evaluate_route(
        self,
        recipe: Recipe,
        inventory: Sequence[Any],
        offers: Sequence[Any],
        *,
        reserved_uids: AbstractSet[str] = frozenset(),
        reserved_slots: AbstractSet[str] = frozenset(),
    ) -> CraftEvaluation:
        """Evaluate one recipe route against unreserved active inventory and shop offers."""
        active_units = extract_active_units(inventory)
        stashed_canonical = {self.resolve_id(eid) for eid in _extract_stashed_entity_ids(inventory)}
        shop_units = extract_shop_units(offers)

        used_uids: set[str] = set(reserved_uids)
        used_slots: set[str] = set(reserved_slots)

        consumed_uids: list[str] = []
        consumed_slots: list[str] = []
        missing_by_canonical: dict[str, list[Any]] = {}
        notes: list[str] = []
        known_gold_cost = 0
        has_unknown_price = False

        requirements: list[tuple[str, int, bool]] = [
            (part.entity_id, part.quantity, False) for part in recipe.parts
        ]
        if recipe.scroll_id is not None:
            requirements.append((recipe.scroll_id, 1, True))

        for raw_entity_id, quantity, is_scroll in requirements:
            target_canonical = self.resolve_id(raw_entity_id)
            remaining = quantity

            # 1. Consume unreserved active inventory instances first.
            for unit in active_units:
                if remaining == 0:
                    break
                if unit.uid in used_uids:
                    continue
                if self.resolve_id(unit.entity_id) == target_canonical:
                    used_uids.add(unit.uid)
                    consumed_uids.append(unit.uid)
                    remaining -= 1

            # 2. Consume cheapest priced unreserved shop offers next, then unknown-price offers.
            if remaining > 0:
                matching_offers = [
                    offer
                    for offer in shop_units
                    if offer.slot_id not in used_slots
                    and self.resolve_id(offer.entity_id) == target_canonical
                ]
                matching_offers.sort(
                    key=lambda o: (
                        o.price is None,
                        o.price if o.price is not None else 0,
                        o.slot_id,
                    )
                )
                for offer in matching_offers:
                    if remaining == 0:
                        break
                    used_slots.add(offer.slot_id)
                    consumed_slots.append(offer.slot_id)
                    remaining -= 1
                    if offer.price is None:
                        has_unknown_price = True
                        kind = "卷轴" if is_scroll else "组件"
                        notes.append(
                            f"{kind} {raw_entity_id}（货位 {offer.slot_id}）价格未知，暂不可确认可合"
                        )
                    elif offer.price == 0:
                        kind = "卷轴" if is_scroll else "组件"
                        notes.append(f"{kind} {raw_entity_id}（货位 {offer.slot_id}）为零价可用")
                    else:
                        known_gold_cost += offer.price

            # 3. Record any still-missing quantity (exposes true scroll/component gaps).
            if remaining > 0:
                if target_canonical in missing_by_canonical:
                    missing_by_canonical[target_canonical][1] += remaining
                else:
                    missing_by_canonical[target_canonical] = [raw_entity_id, remaining]
                if is_scroll:
                    notes.append(f"缺少卷轴：{raw_entity_id} x{remaining}")
                elif target_canonical in stashed_canonical:
                    notes.append(
                        f"缺少可用组件：{raw_entity_id} x{remaining}（寄存中实例不计入可用组件）"
                    )
                else:
                    notes.append(f"缺少组件：{raw_entity_id} x{remaining}")

        missing_parts = tuple(
            RecipePart(entity_id=raw_id, quantity=qty)
            for raw_id, qty in missing_by_canonical.values()
        )
        craftable_now = (not missing_parts) and (not has_unknown_price)
        return CraftEvaluation(
            recipe_id=recipe.recipe_id,
            target_id=recipe.target_id,
            route_name=recipe.route_name,
            consumed_inventory_uids=tuple(consumed_uids),
            consumed_offer_slots=tuple(consumed_slots),
            missing_parts=tuple(missing_parts),
            known_gold_cost=known_gold_cost,
            has_unknown_price=has_unknown_price,
            craftable_now=craftable_now,
            notes=tuple(notes),
        )

    def evaluate_all_routes(
        self,
        target_id: str,
        inventory: Sequence[Any],
        offers: Sequence[Any],
        *,
        reserved_uids: AbstractSet[str] = frozenset(),
        reserved_slots: AbstractSet[str] = frozenset(),
    ) -> tuple[CraftEvaluation, ...]:
        """Evaluate every registered route for `target_id`."""
        routes = self.routes_for(target_id)
        if not routes:
            raise KeyError(f"No recipes registered for target: {target_id!r}")
        return tuple(
            self.evaluate_route(
                recipe,
                inventory,
                offers,
                reserved_uids=reserved_uids,
                reserved_slots=reserved_slots,
            )
            for recipe in routes
        )

    def evaluate_target(
        self,
        target_id: str,
        inventory: Sequence[Any],
        offers: Sequence[Any],
        *,
        reserved_uids: AbstractSet[str] = frozenset(),
        reserved_slots: AbstractSet[str] = frozenset(),
    ) -> CraftEvaluation:
        """Select the best route for `target_id` (craftable > fewer missing > known price > cheaper)."""
        evaluations = self.evaluate_all_routes(
            target_id,
            inventory,
            offers,
            reserved_uids=reserved_uids,
            reserved_slots=reserved_slots,
        )
        return min(
            enumerate(evaluations),
            key=lambda pair: (
                not pair[1].craftable_now,
                sum(part.quantity for part in pair[1].missing_parts),
                pair[1].has_unknown_price,
                pair[1].known_gold_cost,
                len(pair[1].consumed_offer_slots),
                pair[0],
            ),
        )[1]

    def evaluate_joint_crafts(
        self,
        target_ids: Sequence[str],
        inventory: Sequence[Any],
        offers: Sequence[Any],
    ) -> tuple[CraftEvaluation, ...]:
        """Evaluate multiple target crafts with strict single-consumption.

        For small batches (<= 6 targets), uses branch-and-bound search across
        alternative routes so multi-route targets (e.g. Apex, Power Treads,
        Spell Prism) do not greedily consume a shared component needed by a
        co-target, and uncraftable targets do not needlessly block later crafts.
        """
        n = len(target_ids)
        if n == 0:
            return ()

        routes_per_target: list[tuple[Recipe, ...]] = []
        for target_id in target_ids:
            routes = self.routes_for(target_id)
            if not routes:
                raise KeyError(f"No recipes registered for target: {target_id!r}")
            routes_per_target.append(routes)

        if n > 6:
            reserved_uids: set[str] = set()
            reserved_slots: set[str] = set()
            results: list[CraftEvaluation] = []
            for target_id in target_ids:
                evaluation = self.evaluate_target(
                    target_id,
                    inventory,
                    offers,
                    reserved_uids=reserved_uids,
                    reserved_slots=reserved_slots,
                )
                reserved_uids.update(evaluation.consumed_inventory_uids)
                reserved_slots.update(evaluation.consumed_offer_slots)
                results.append(evaluation)
            return tuple(results)

        active_units = extract_active_units(inventory)
        shop_units = extract_shop_units(offers)

        best_key: tuple[int, int, int, int, tuple[int, ...]] | None = None
        best_chosen: list[CraftEvaluation | None] = [None] * n
        best_reserved_uids: set[str] = set()
        best_reserved_slots: set[str] = set()
        current_chosen: list[CraftEvaluation | None] = [None] * n

        def _search(
            idx: int,
            res_uids: set[str],
            res_slots: set[str],
            craft_count: int,
            prio_mask: int,
            total_cost: int,
            total_slots: int,
            route_tie: tuple[int, ...],
        ) -> None:
            nonlocal best_key, best_chosen, best_reserved_uids, best_reserved_slots
            if best_key is not None and craft_count + (n - idx) < best_key[0]:
                return
            if idx == n:
                key = (craft_count, prio_mask, -total_cost, -total_slots, route_tie)
                if best_key is None or key > best_key:
                    best_key = key
                    best_chosen = list(current_chosen)
                    best_reserved_uids = set(res_uids)
                    best_reserved_slots = set(res_slots)
                return

            # Try each craftable route for target idx.
            any_craftable = False
            for r_idx, recipe in enumerate(routes_per_target[idx]):
                ev = self.evaluate_route(
                    recipe,
                    active_units,
                    shop_units,
                    reserved_uids=res_uids,
                    reserved_slots=res_slots,
                )
                if not ev.craftable_now:
                    continue
                any_craftable = True
                current_chosen[idx] = ev
                next_uids = res_uids | set(ev.consumed_inventory_uids)
                next_slots = res_slots | set(ev.consumed_offer_slots)
                _search(
                    idx + 1,
                    next_uids,
                    next_slots,
                    craft_count + 1,
                    prio_mask | (1 << (n - 1 - idx)),
                    total_cost + ev.known_gold_cost,
                    total_slots + len(ev.consumed_offer_slots),
                    route_tie + (-r_idx,),
                )
            current_chosen[idx] = None

            # Defer target idx if not craftable or if deferring could unlock more total crafts.
            if (not any_craftable) or (best_key is None or craft_count + (n - idx - 1) >= best_key[0]):
                _search(
                    idx + 1,
                    res_uids,
                    res_slots,
                    craft_count,
                    prio_mask,
                    total_cost,
                    total_slots,
                    route_tie + (-len(routes_per_target[idx]),),
                )

        _search(0, set(), set(), 0, 0, 0, 0, ())

        # Fill in evaluations for any uncrafted targets against remaining unreserved resources.
        final_uids = set(best_reserved_uids)
        final_slots = set(best_reserved_slots)
        final_results: list[CraftEvaluation] = []
        for idx, ev in enumerate(best_chosen):
            if ev is not None:
                final_results.append(ev)
            else:
                fallback = self.evaluate_target(
                    target_ids[idx],
                    inventory,
                    offers,
                    reserved_uids=final_uids,
                    reserved_slots=final_slots,
                )
                final_uids.update(fallback.consumed_inventory_uids)
                final_slots.update(fallback.consumed_offer_slots)
                final_results.append(fallback)
        return tuple(final_results)


DEFAULT_ALIASES: dict[str, str] = {
    "弩炮": "ballista",
    "魔龙枪": "dragon_lance",
    "附魔箭袋": "enchanted_quiver",
    "弩炮卷轴": "ballista_scroll",
    "飓风长戟": "hurricane_pike",
    "推推棒": "force_staff",
    "原力法杖": "force_staff",
    "飓风长戟卷轴": "hurricane_pike_scroll",
    "法术棱镜": "spell_prism",
    "加速护符": "quickening_charm",
    "玲珑心": "octarine_core",
    "慧光": "kaya",
    "法术棱镜卷轴": "spell_prism_scroll",
    "护腕": "bracer",
    "双护腕": "double_bracer",
}


def _baseline_recipe_graph() -> RecipeGraph:
    """The five legacy development routes, without independently verified provenance."""
    return RecipeGraph(
        recipes=(
            Recipe(
                recipe_id="ballista_default",
                target_id="ballista",
                parts=(
                    RecipePart("dragon_lance", 1),
                    RecipePart("enchanted_quiver", 1),
                ),
                scroll_id="ballista_scroll",
                route_name="default",
            ),
            Recipe(
                recipe_id="hurricane_pike_default",
                target_id="hurricane_pike",
                parts=(
                    RecipePart("dragon_lance", 1),
                    RecipePart("force_staff", 1),
                ),
                scroll_id="hurricane_pike_scroll",
                route_name="default",
            ),
            Recipe(
                recipe_id="spell_prism_octarine",
                target_id="spell_prism",
                parts=(
                    RecipePart("quickening_charm", 1),
                    RecipePart("octarine_core", 1),
                ),
                scroll_id="spell_prism_scroll",
                route_name="octarine",
            ),
            Recipe(
                recipe_id="spell_prism_kaya",
                target_id="spell_prism",
                parts=(
                    RecipePart("quickening_charm", 1),
                    RecipePart("kaya", 1),
                ),
                scroll_id="spell_prism_scroll",
                route_name="kaya",
            ),
            Recipe(
                recipe_id="double_bracer_default",
                target_id="double_bracer",
                parts=(RecipePart("bracer", 2),),
                scroll_id=None,
                route_name="default",
            ),
        ),
        aliases=DEFAULT_ALIASES,
    )


def load_recipe_profile(path: str | Path) -> RecipeGraph:
    """Load reviewed, patch-specific recipe evidence.

    A profile can extend the legacy graph with explicit replacements or provide
    a standalone catalog containing only sourced routes.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("verified") is not True:
        raise ValueError("配方文件必须使用版本 1 并经用户核对（verified=true）")
    patch = _validate_non_empty_str(data.get("patch"), "patch")
    rows = data.get("recipes")
    alias_rows = data.get("aliases", [])
    replaced = data.get("replace_targets", [])
    direct_rows = data.get("direct_purchases", [])
    inherit_baseline = data.get("inherit_baseline", True)
    if type(inherit_baseline) is not bool:
        raise ValueError("inherit_baseline 必须为布尔值")
    if not all(isinstance(value, list) for value in (rows, alias_rows, replaced, direct_rows)):
        raise ValueError("recipes、aliases、replace_targets 与 direct_purchases 必须为数组")
    direct_ids = set()
    for row in direct_rows:
        if not isinstance(row, dict):
            raise ValueError("直购装备记录必须为对象")
        _validate_non_empty_str(row.get("source"), "direct purchase source")
        entity_id = normalize_entity_id(_validate_non_empty_str(row.get("entity_id"), "entity_id"))
        if not entity_id or entity_id in direct_ids:
            raise ValueError("直购装备必须使用不重复的规范名称")
        direct_ids.add(entity_id)
    baseline = _baseline_recipe_graph() if inherit_baseline else RecipeGraph()
    aliases = dict(DEFAULT_ALIASES)
    aliases = {normalize_entity_id(key): normalize_entity_id(value) for key, value in aliases.items()}
    new_routes = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("parts"), list):
            raise ValueError("配方记录必须为对象且含 parts 数组")
        parts = []
        for raw_part in row["parts"]:
            if not isinstance(raw_part, dict) or "quantity" not in raw_part:
                raise ValueError("配方组件必须明确填写数量")
            parts.append(RecipePart(raw_part.get("entity_id"), raw_part["quantity"]))
        _validate_non_empty_str(row.get("source"), "recipe source")
        new_routes.append(Recipe(row.get("recipe_id"), row.get("target_id"), tuple(parts),
                                 row.get("scroll_id"), row.get("route_name", "default"),
                                 row["source"], patch, row.get("reference_scroll_gold")))
    all_routes = (*baseline.recipes, *new_routes)
    canonical_ids = {normalize_entity_id(item) for recipe in all_routes
                     for item in (recipe.target_id, *(part.entity_id for part in recipe.parts), recipe.scroll_id)
                     if item is not None} | direct_ids
    for row in alias_rows:
        if not isinstance(row, dict):
            raise ValueError("别名记录必须为对象")
        _validate_non_empty_str(row.get("source"), "alias source")
        alias = normalize_entity_id(_validate_non_empty_str(row.get("alias"), "alias"))
        target = normalize_entity_id(_validate_non_empty_str(row.get("entity_id"), "entity_id"))
        if not alias or not target or alias == target:
            raise ValueError("别名必须与其有效的规范名不同")
        if alias in canonical_ids or alias in aliases:
            raise ValueError(f"别名重复或会覆盖现有规范名: {alias}")
        aliases[alias] = target
    for alias, target in aliases.items():
        if target in aliases:
            raise ValueError(f"别名必须直接关联规范实体，不支持别名链: {alias}")
    if not all(canonical_ids) or canonical_ids & aliases.keys():
        raise ValueError("配方中必须使用规范实体名称，不能使用别名或空规范名")
    replaced_ids = {baseline.resolve_id(_validate_non_empty_str(target, "replace_targets")) for target in replaced}
    baseline_targets = {baseline.resolve_id(recipe.target_id) for recipe in baseline.recipes}
    new_targets = {normalize_entity_id(recipe.target_id) for recipe in new_routes}
    if not replaced_ids <= baseline_targets:
        raise ValueError("replace_targets 只能包含现有基线目标")
    if not replaced_ids <= new_targets:
        raise ValueError("替换基线目标时必须提供已核对的替代配方")
    if baseline_targets & new_targets != replaced_ids:
        raise ValueError("覆盖现有目标时请明确指定 replace_targets，以免混入未核验路线")
    recipes = [recipe for recipe in baseline.recipes if baseline.resolve_id(recipe.target_id) not in replaced_ids]
    recipes.extend(new_routes)
    return RecipeGraph(recipes, aliases=aliases, direct_purchases=direct_ids)


def default_recipe_graph() -> RecipeGraph:
    """Load the explicit recipe evidence profile when configured; otherwise use the baseline."""
    path = os.environ.get("MIDWAY_RECIPE_PROFILE")
    return load_recipe_profile(path) if path else _baseline_recipe_graph()


def recipe_coverage(graph: RecipeGraph, item_names: Iterable[str]) -> dict:
    """Report catalog coverage without classifying unknown items as craftable."""
    names = {graph.resolve_id(name): name for name in sorted(set(item_names))}
    grouped = {}
    for recipe in graph.recipes:
        grouped.setdefault(graph.resolve_id(recipe.target_id), []).append(recipe)
    return dict(catalog_item_count=len(names), recipe_route_count=len(graph.recipes),
                verified_route_count=sum(recipe.source is not None for recipe in graph.recipes),
                targets=[dict(entity_id=target, routes=[dict(recipe_id=recipe.recipe_id,
                              source=recipe.source, patch=recipe.patch,
                              reference_scroll_gold=recipe.reference_scroll_gold) for recipe in routes])
                         for target, routes in sorted(grouped.items())],
                direct_purchases=[names[target] for target in sorted(names.keys() & graph.direct_purchases)],
                no_known_recipe=[names[target] for target in sorted(names.keys() - grouped.keys() - graph.direct_purchases)])
