"""Midway Advisor pure-stdlib decision engine package (v0.7 recipes/sockets/budget + v0.8 build/npc/endgame/replay)."""
from __future__ import annotations

import importlib
from typing import Any

from . import recipes, sockets
from .recipes import (
    CraftEvaluation,
    OwnedUnit,
    Recipe,
    RecipeGraph,
    RecipePart,
    ShopUnit,
    default_recipe_graph,
    extract_active_units,
    extract_shop_units,
    normalize_entity_id,
)
from .sockets import (
    CurseStatus,
    DismantleReport,
    SocketAugment,
    SocketDecisionSummary,
    SocketedItem,
    active_augments,
    analyze_dismantle,
    assess_sockets_and_curses,
    can_socket,
    coerce_socketed_item,
    empty_sockets,
)

_LAZY_SUBMODULES = frozenset({"budget", "build", "npc", "endgame", "replay_v08"})

__all__ = [
    "recipes",
    "sockets",
    "budget",
    "build",
    "npc",
    "endgame",
    "replay_v08",
    "RecipePart",
    "Recipe",
    "OwnedUnit",
    "ShopUnit",
    "CraftEvaluation",
    "RecipeGraph",
    "default_recipe_graph",
    "extract_active_units",
    "extract_shop_units",
    "normalize_entity_id",
    "SocketAugment",
    "SocketedItem",
    "CurseStatus",
    "DismantleReport",
    "SocketDecisionSummary",
    "active_augments",
    "empty_sockets",
    "can_socket",
    "analyze_dismantle",
    "assess_sockets_and_curses",
    "coerce_socketed_item",
]


def __getattr__(name: str) -> Any:
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f"{__name__}.{name}")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
