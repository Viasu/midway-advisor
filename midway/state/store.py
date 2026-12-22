import json
import shutil
import sqlite3
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from midway.domain import Advice, ItemInstance, PendingCheck, RunState
from midway.state.events import (
    AdviceShown,
    RunEvent,
    event_from_dict,
    event_to_dict,
    state_from_dict,
    state_to_dict,
)
from midway.state.replay import ReplayResult, replay_events

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS snapshot (
    snapshot_id TEXT PRIMARY KEY,
    source TEXT,
    patch TEXT,
    created_ms INTEGER,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entity (
    entity_id TEXT PRIMARY KEY,
    kind TEXT,
    name TEXT,
    payload_json TEXT
);

CREATE TABLE IF NOT EXISTS alias (
    alias TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL,
    locale TEXT DEFAULT 'zh-CN',
    FOREIGN KEY(entity_id) REFERENCES entity(entity_id)
);

CREATE TABLE IF NOT EXISTS recipe (
    recipe_id TEXT PRIMARY KEY,
    target_id TEXT NOT NULL,
    scroll_id TEXT,
    route_name TEXT DEFAULT 'default'
);

CREATE TABLE IF NOT EXISTS recipe_part (
    recipe_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(recipe_id, entity_id),
    FOREIGN KEY(recipe_id) REFERENCES recipe(recipe_id)
);

CREATE TABLE IF NOT EXISTS run (
    run_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    shop_revision INTEGER NOT NULL,
    hero TEXT NOT NULL,
    difficulty INTEGER NOT NULL,
    room INTEGER NOT NULL,
    phase TEXT NOT NULL,
    scene TEXT NOT NULL,
    state_json TEXT NOT NULL,
    initial_state_json TEXT NOT NULL,
    updated_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS event (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    dedup_key TEXT NOT NULL,
    event_type TEXT NOT NULL,
    frame_id INTEGER,
    shop_revision INTEGER,
    timestamp_ms INTEGER NOT NULL,
    source TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE(run_id, dedup_key)
);

CREATE TABLE IF NOT EXISTS instance (
    run_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    location TEXT NOT NULL,
    slot INTEGER,
    socket_capacity INTEGER NOT NULL DEFAULT 0,
    due_room INTEGER,
    negative_effects_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(run_id, uid)
);

CREATE INDEX IF NOT EXISTS idx_instance_run_uid ON instance (run_id, uid);

CREATE TABLE IF NOT EXISTS socket (
    run_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    slot_index INTEGER NOT NULL,
    augment_json TEXT NOT NULL,
    PRIMARY KEY(run_id, uid, slot_index)
);

CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    description TEXT NOT NULL,
    target_uid TEXT,
    due_room INTEGER,
    slot_id TEXT
);

CREATE TABLE IF NOT EXISTS advice (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    shop_revision INTEGER NOT NULL,
    scene TEXT NOT NULL,
    action TEXT NOT NULL,
    target_id TEXT,
    cost INTEGER,
    balance INTEGER,
    reason TEXT NOT NULL,
    expires_ms INTEGER NOT NULL,
    payload_json TEXT NOT NULL
);
"""


def backup_before_migrate(
    db_path: Path | str,
    *,
    backup_dir: Path | str | None = None,
) -> Path | None:
    """Create a timestamped SQLite backup before schema migration."""
    if str(db_path) == ":memory:":
        return None
    src = Path(db_path)
    if not src.exists():
        return None
    dest_dir = Path(backup_dir) if backup_dir is not None else src.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    ts = int(time.time() * 1000)
    backup_path = dest_dir / f"{src.stem}.backup-{ts}{src.suffix or '.sqlite'}"
    suffix_idx = 0
    while backup_path.exists():
        suffix_idx += 1
        backup_path = dest_dir / f"{src.stem}.backup-{ts}-{suffix_idx}{src.suffix or '.sqlite'}"

    try:
        src_conn = sqlite3.connect(str(src))
        try:
            dst_conn = sqlite3.connect(str(backup_path))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
    except sqlite3.Error:
        shutil.copy2(src, backup_path)
    return backup_path


class StateStore:
    """Optional local SQLite persistence for event-sourced RunState."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path: Path | str = ":memory:" if str(db_path) == ":memory:" else Path(db_path)
        if isinstance(self.db_path, Path):
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.execute("PRAGMA user_version")
        current_version = cur.fetchone()[0]
        if current_version < SCHEMA_VERSION:
            if current_version > 0 and isinstance(self.db_path, Path):
                backup_before_migrate(self.db_path)
            self.conn.executescript(SCHEMA_SQL)
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "StateStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def list_tables(self) -> set[str]:
        rows = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {row["name"] for row in rows}

    def save_run_initial_state(self, initial_state: RunState) -> None:
        now_ms = int(time.time() * 1000)
        state_json = json.dumps(state_to_dict(initial_state), ensure_ascii=False, sort_keys=True)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                INSERT INTO run (
                    run_id, snapshot_id, revision, shop_revision, hero, difficulty,
                    room, phase, scene, state_json, initial_state_json, updated_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    initial_state_json = excluded.initial_state_json
                """,
                (
                    initial_state.run_id,
                    initial_state.snapshot_id,
                    initial_state.revision,
                    initial_state.shop_revision,
                    initial_state.hero,
                    initial_state.difficulty,
                    initial_state.room,
                    initial_state.phase,
                    initial_state.scene,
                    state_json,
                    state_json,
                    now_ms,
                ),
            )
            self._sync_inventory_and_pending(initial_state)
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def _sync_inventory_and_pending(self, state: RunState) -> None:
        self.conn.execute("DELETE FROM socket WHERE run_id = ?", (state.run_id,))
        self.conn.execute("DELETE FROM instance WHERE run_id = ?", (state.run_id,))
        for item in state.inventory:
            self.conn.execute(
                """
                INSERT INTO instance (
                    run_id, uid, entity_id, location, slot, socket_capacity,
                    due_room, negative_effects_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state.run_id,
                    item.uid,
                    item.entity_id,
                    item.location,
                    item.slot,
                    item.socket_capacity,
                    item.due_room,
                    json.dumps(list(item.negative_effects), ensure_ascii=False),
                ),
            )
            for idx, aug in enumerate(item.augments):
                self.conn.execute(
                    """
                    INSERT INTO socket (run_id, uid, slot_index, augment_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        state.run_id,
                        item.uid,
                        idx,
                        json.dumps(aug, ensure_ascii=False),
                    ),
                )

        self.conn.execute("DELETE FROM pending WHERE run_id = ?", (state.run_id,))
        for check in state.pending:
            if isinstance(check, PendingCheck):
                self.conn.execute(
                    """
                    INSERT INTO pending (run_id, kind, description, target_uid, due_room, slot_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        state.run_id,
                        check.kind,
                        check.description,
                        check.target_uid,
                        check.due_room,
                        check.slot_id,
                    ),
                )
            else:
                self.conn.execute(
                    """
                    INSERT INTO pending (run_id, kind, description, target_uid, due_room, slot_id)
                    VALUES (?, ?, ?, NULL, NULL, NULL)
                    """,
                    (state.run_id, "generic", str(check)),
                )

    def _insert_advice(self, advice: Advice) -> None:
        self.conn.execute(
            """
            INSERT INTO advice (
                run_id, revision, shop_revision, scene, action, target_id,
                cost, balance, reason, expires_ms, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                advice.run_id,
                advice.revision,
                advice.shop_revision,
                advice.scene,
                advice.action,
                advice.target_id,
                advice.cost,
                advice.balance,
                advice.reason,
                advice.expires_ms,
                json.dumps(asdict(advice), ensure_ascii=False, sort_keys=True),
            ),
        )

    def append_event_and_sync_state(
        self,
        event: RunEvent,
        new_state: RunState,
        *,
        initial_state: RunState | None = None,
        advice: Advice | None = None,
    ) -> None:
        """Atomically append event and sync run, inventory, sockets, pending, and advice."""
        now_ms = int(time.time() * 1000)
        event_payload = json.dumps(event_to_dict(event), ensure_ascii=False, sort_keys=True)
        new_state_json = json.dumps(state_to_dict(new_state), ensure_ascii=False, sort_keys=True)
        init_json = json.dumps(
            state_to_dict(initial_state if initial_state is not None else new_state),
            ensure_ascii=False,
            sort_keys=True,
        )

        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                INSERT INTO event (
                    event_id, run_id, dedup_key, event_type, frame_id,
                    shop_revision, timestamp_ms, source, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.run_id,
                    event.dedup_key,
                    event.event_type,
                    event.frame_id,
                    event.shop_revision,
                    event.timestamp_ms,
                    event.source,
                    event_payload,
                ),
            )
            self.conn.execute(
                """
                INSERT INTO run (
                    run_id, snapshot_id, revision, shop_revision, hero, difficulty,
                    room, phase, scene, state_json, initial_state_json, updated_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    snapshot_id = excluded.snapshot_id,
                    revision = excluded.revision,
                    shop_revision = excluded.shop_revision,
                    hero = excluded.hero,
                    difficulty = excluded.difficulty,
                    room = excluded.room,
                    phase = excluded.phase,
                    scene = excluded.scene,
                    state_json = excluded.state_json,
                    updated_ms = excluded.updated_ms
                """,
                (
                    new_state.run_id,
                    new_state.snapshot_id,
                    new_state.revision,
                    new_state.shop_revision,
                    new_state.hero,
                    new_state.difficulty,
                    new_state.room,
                    new_state.phase,
                    new_state.scene,
                    new_state_json,
                    init_json,
                    now_ms,
                ),
            )
            self._sync_inventory_and_pending(new_state)
            if isinstance(event, AdviceShown):
                self._insert_advice(event.advice)
            elif advice is not None:
                self._insert_advice(advice)
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def load_run_events(self, run_id: str) -> list[RunEvent]:
        rows = self.conn.execute(
            "SELECT payload_json FROM event WHERE run_id = ? ORDER BY seq ASC",
            (run_id,),
        ).fetchall()
        return [event_from_dict(json.loads(row["payload_json"])) for row in rows]

    def load_run_initial_state(self, run_id: str) -> RunState | None:
        row = self.conn.execute(
            "SELECT initial_state_json FROM run WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return state_from_dict(json.loads(row["initial_state_json"]))

    def load_run_state(self, run_id: str) -> RunState | None:
        row = self.conn.execute(
            "SELECT state_json FROM run WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        return state_from_dict(json.loads(row["state_json"]))

    def load_instances(self, run_id: str) -> list[ItemInstance]:
        rows = self.conn.execute(
            """
            SELECT uid, entity_id, location, slot, socket_capacity, due_room, negative_effects_json
            FROM instance
            WHERE run_id = ?
            ORDER BY uid ASC
            """,
            (run_id,),
        ).fetchall()
        items: list[ItemInstance] = []
        for row in rows:
            socket_rows = self.conn.execute(
                """
                SELECT augment_json FROM socket
                WHERE run_id = ? AND uid = ?
                ORDER BY slot_index ASC
                """,
                (run_id, row["uid"]),
            ).fetchall()
            augments = tuple(json.loads(s["augment_json"]) for s in socket_rows)
            negatives = tuple(json.loads(row["negative_effects_json"]))
            items.append(
                ItemInstance(
                    uid=row["uid"],
                    entity_id=row["entity_id"],
                    location=row["location"],
                    slot=row["slot"],
                    socket_capacity=row["socket_capacity"],
                    augments=augments,
                    negative_effects=negatives,
                    due_room=row["due_room"],
                )
            )
        return items

    def load_pending(self, run_id: str) -> list[PendingCheck]:
        rows = self.conn.execute(
            """
            SELECT kind, description, target_uid, due_room, slot_id
            FROM pending
            WHERE run_id = ?
            ORDER BY id ASC
            """,
            (run_id,),
        ).fetchall()
        return [
            PendingCheck(
                kind=row["kind"],
                description=row["description"],
                target_uid=row["target_uid"],
                due_room=row["due_room"],
                slot_id=row["slot_id"],
            )
            for row in rows
        ]

    def reconstruct_run(
        self,
        run_id: str,
        *,
        initial_state: RunState | None = None,
    ) -> ReplayResult:
        init = initial_state if initial_state is not None else self.load_run_initial_state(run_id)
        if init is None:
            raise ValueError(f"run_id {run_id!r} not found in store")
        events = self.load_run_events(run_id)
        return replay_events(init, events)
