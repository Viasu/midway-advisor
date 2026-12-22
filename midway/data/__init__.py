"""Data adapters, snapshot validation, and rollback-safe catalog management."""
from .catalog import (
    SCHEMA_VERSION,
    backup_path_for,
    build_snapshot_meta,
    publish_snapshot,
    read_snapshot,
    sync_catalog,
    validate_snapshot,
)
from .providers import (
    UA,
    ProviderMeta,
    Visible,
    atomic_write_json,
    clean,
    dotacounterpick,
    fetch_html,
    midwaystats,
    parse_provider_date,
)

__all__ = [
    "SCHEMA_VERSION",
    "UA",
    "ProviderMeta",
    "Visible",
    "atomic_write_json",
    "backup_path_for",
    "build_snapshot_meta",
    "clean",
    "dotacounterpick",
    "fetch_html",
    "midwaystats",
    "parse_provider_date",
    "publish_snapshot",
    "read_snapshot",
    "sync_catalog",
    "validate_snapshot",
]
