"""Opt-in offline action journal, separate from the OpenDota events queue."""
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4
import json
import os
import hashlib

from ..domain import RunState
from ..state.events import state_to_dict
from .providers.base import atomic_write_json


SCHEMA_VERSION = 1
SLOT_ACTIONS = frozenset({"buy", "pin", "craft"})
OTHER_ACTIONS = frozenset({"skip", "refresh", "buy_life", "cleanse"})


def _timestamp():
    return datetime.now(timezone.utc).isoformat()


def _json_copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _match_id(value):
    if (type(value) not in (str, int) or not str(value).isascii()
            or not str(value).isdigit() or len(str(value)) > 20 or int(value) <= 0):
        raise ValueError("比赛 ID 必须为正整数")
    return str(int(value))


def _check_selected(action, slot_ids, offers):
    if not isinstance(action, str) or action not in SLOT_ACTIONS | OTHER_ACTIONS:
        raise ValueError("无效研究动作")
    if isinstance(slot_ids, str) or not isinstance(slot_ids, Sequence):
        raise ValueError("选中货位必须为数组")
    if any(not isinstance(slot, str) or not slot for slot in slot_ids):
        raise ValueError("货位编号不能为空")
    if len(set(slot_ids)) != len(slot_ids):
        raise ValueError("不能重复选择货位")
    known = {offer["slot_id"]: offer for offer in offers}
    if action in SLOT_ACTIONS:
        if not slot_ids or not set(slot_ids) <= known.keys():
            raise ValueError("选中货位必须属于行动前货架")
        required = "buy" if action == "craft" else action
        if any(required not in known[slot].get("actions", ()) for slot in slot_ids):
            raise ValueError("选中货位不支持该动作")
    elif slot_ids:
        raise ValueError("该动作不接受商品货位")
    return {"action": action, "slot_ids": list(slot_ids)}


def _validate_offers(offers, generation):
    if not isinstance(offers, list):
        raise ValueError("研究记录缺少完整货架")
    slots = set()
    for offer in offers:
        if not isinstance(offer, dict):
            raise ValueError("无效货位数据")
        slot, entity = offer.get("slot_id"), offer.get("entity_id")
        if (not isinstance(slot, str) or not slot.strip() or slot in slots
                or not isinstance(entity, str) or not entity.strip()
                or offer.get("shop_revision") != generation):
            raise ValueError("货位编号重复、名称无效或货架版本不匹配")
        price = offer.get("price")
        if price is not None and (type(price) is not int or price < 0):
            raise ValueError("商品价格必须为非负整数或空值")
        if "price" not in offer:
            raise ValueError("商品价格字段缺失")
        actions = offer.get("actions")
        if not isinstance(actions, list) or any(not isinstance(a, str) or not a for a in actions):
            raise ValueError("商品动作字段无效")
        slots.add(slot)


class ResearchJournal:
    """One-process journal store, lazily written only after explicit user opt-in.

    The server should call `record` while its current-result lock is held, using
    the authoritative RunState and result rather than client-supplied snapshots.
    Missing values remain null; candidate completeness is the person's explicit
    declaration. Association never downloads or infers a game result.
    """
    def __init__(self, path):
        self.path = Path(path)
        self._lock = RLock()

    def _read_locked(self):
        try:
            payload = json.loads(self.path.read_text(encoding="utf8"))
        except FileNotFoundError:
            return []
        if (not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION
                or not isinstance(payload.get("records"), list)):
            raise ValueError("研究记录文件格式无效")
        rows = payload["records"]
        ids, keys = set(), set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("record_id"), str):
                raise ValueError("无效研究记录")
            try:
                state, selected = row["pre_action"], row["selected"]
                key = state["run_id"], state["revision"]
                _validate_offers(state["offers"], state["shop_revision"])
                _check_selected(selected["action"], selected["slot_ids"], state["offers"])
                if not isinstance(state["inventory"], list):
                    raise ValueError("研究记录缺少库存")
                if row.get("match_id") is not None and _match_id(row["match_id"]) != row["match_id"]:
                    raise ValueError("比赛 ID 格式无效")
                if row.get("won") is not None and (type(row["won"]) is not bool or row.get("match_id") is None):
                    raise ValueError("研究结果无效")
            except (KeyError, TypeError) as error:
                raise ValueError("研究记录字段缺损") from error
            if row["record_id"] in ids or key in keys:
                raise ValueError("研究记录重复")
            ids.add(row["record_id"])
            keys.add(key)
        return rows

    def read(self):
        """Return independent local records; missing files are empty journals."""
        with self._lock:
            return self._read_locked()

    def _write_locked(self, rows):
        atomic_write_json(self.path, {"schema_version": SCHEMA_VERSION, "records": rows})

    def _archive_snapshot(self, state, snapshot):
        if snapshot is None:
            return
        digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()[:16]
        if digest != state.snapshot_id:
            raise ValueError("研究统计快照与本局不匹配")
        folder = self.path.parent / (self.path.stem + "-snapshots")
        path = folder / f"{digest}.json"
        if path.exists():
            existing = json.loads(path.read_text(encoding="utf8"))
            if existing != snapshot:
                raise ValueError("研究统计快照档案冲突")
        else:
            atomic_write_json(path, snapshot)

    @contextmanager
    def _mutation(self):
        """Serialize read-modify-write across webpage and Qt server processes."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_name(self.path.name + ".lock")
        with self._lock, lock_path.open("a+b") as lock:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def record(self, state: RunState, result: Mapping, *, action, slot_ids=(),
               opt_in=False, candidates_complete=False, observed_context=None, snapshot=None):
        """Record one explicitly selected action at a confirmed shop revision."""
        if opt_in is not True or candidates_complete is not True:
            raise ValueError("记录研究数据前请确认授权及行动前全部候选项")
        if not isinstance(state, RunState) or state.phase != "shop" or state.revision < 1:
            raise ValueError("只记录已确认的商店行动")
        if not isinstance(result, Mapping) or any(result.get(key) != getattr(state, key)
                for key in ("run_id", "revision", "snapshot_id", "shop_revision", "room")):
            raise ValueError("推荐结果与行动前状态不匹配")
        before = _json_copy(state_to_dict(state))
        if observed_context is not None and not isinstance(observed_context, Mapping):
            raise ValueError("行动前补充上下文必须为对象")
        context = _json_copy(dict(observed_context or {}))
        _validate_offers(before["offers"], state.shop_revision)
        selected = _check_selected(action, slot_ids, before["offers"])
        # Save only decision-related data; omit UI status, expiry clocks and debug events.
        recommendation = _json_copy({k: result[k] for k in ("choices", "budget", "build", "team", "round", "recipe_catalog_id") if k in result})
        with self._mutation():
            rows = self._read_locked()
            for row in rows:
                previous = row["pre_action"]
                if previous["run_id"] == state.run_id and previous["revision"] == state.revision:
                    if previous == before and row["selected"] == selected and row.get("observed_context", {}) == context:
                        self._archive_snapshot(state, snapshot)
                        return row
                    raise ValueError("此对局版本已有不同研究动作，请更新行动前状态")
            if any(row["pre_action"]["run_id"] == state.run_id and row.get("match_id") is not None for row in rows):
                raise ValueError("已关联比赛结果的对局不再接受行动前记录")
            row = {"record_id": uuid4().hex, "recorded_at": _timestamp(),
                   "source": "manual", "candidates_complete": True,
                   "pre_action": before, "observed_context": context, "selected": selected, "recommendation": recommendation,
                   "match_id": None, "won": None, "associated_at": None}
            rows.append(row)
            self._archive_snapshot(state, snapshot)
            self._write_locked(rows)
            return row

    def associate_run(self, run_id, *, match_id, won=None, opt_in=False):
        """Attach manually reported public match identity and optional outcome."""
        if opt_in is not True:
            raise ValueError("请确认比赛结果关联授权")
        if not isinstance(run_id, str) or not run_id or (won is not None and type(won) is not bool):
            raise ValueError("对局编号或比赛结果无效")
        normalized = _match_id(match_id)
        with self._mutation():
            rows = self._read_locked()
            targets = [row for row in rows if row["pre_action"]["run_id"] == run_id]
            if not targets:
                raise ValueError("该对局没有研究记录")
            if any(row.get("match_id") not in (None, normalized) or
                    (won is not None and row.get("won") not in (None, won)) for row in targets):
                raise ValueError("该对局已有冲突的比赛关联")
            if any(row.get("match_id") == normalized and row["pre_action"]["run_id"] != run_id for row in rows):
                raise ValueError("该比赛 ID 已关联另一局研究记录")
            changed = False
            for row in targets:
                outcome = row.get("won") if won is None else won
                if row.get("match_id") != normalized or row.get("won") != outcome:
                    row.update(match_id=normalized, won=outcome, associated_at=_timestamp())
                    changed = True
            if changed:
                self._write_locked(rows)
            return targets
