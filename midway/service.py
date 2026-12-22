import hashlib
import json
import threading
import time
import uuid
from copy import deepcopy
from dataclasses import asdict

from engine import plan
from .compat import from_manual
from .manual_state import reconcile_manual
from .decision import integrated_decision, integrated_advice
from .engine.recipes import default_recipe_graph
from .state.events import event_to_dict
from .state.reducer import make_initial_state
from .state.replay import replay_events


class Run:
    def __init__(self, snapshot):
        self.id = uuid.uuid4().hex
        self.snapshot = snapshot
        self.recipe_graph = default_recipe_graph()
        self.snapshot_id = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()[:16]
        self.changed = threading.Condition()
        self.revision = self.event = 0
        self.state = self.result = None
        self.confirmed_state = None
        self.decision_context = None
        self.events = []
        self.checkpoints = []
        self.closed = False
        self.touched = time.monotonic()

    def publish(self, state=None, result=None):
        self.state, self.result = state, result
        self.event += 1
        self.changed.notify_all()

    def close(self):
        with self.changed:
            self.closed = True
            self.confirmed_state = self.decision_context = None
            self.events.clear()
            self.checkpoints.clear()
            self.publish()

    def watch(self, after):
        with self.changed:
            self.changed.wait_for(lambda: self.closed or self.event != after, timeout=15)
            ttl = self.result["advice"]["expires_ms"]-int(time.monotonic()*1000) if self.result else 0
            return dict(event=self.event, closed=self.closed, result=self.result if ttl>0 else None, ttl=ttl)

    def renew(self, revision):
        with self.changed:
            if self.result and revision == self.revision:
                advice = dict(self.result["advice"], expires_ms=int(time.monotonic()*1000)+30000)
                self.publish(self.state, dict(self.result, advice=advice))

    def history(self):
        with self.changed:
            events = tuple(self.events)
        replay = replay_events(make_initial_state(self.id, self.snapshot_id), events)
        return dict(events=[event_to_dict(event) for event in events],
                    applied=replay.applied_count, rejected=replay.rejected,
                    mis_deductions=replay.mis_deductions, duplicate_buys=replay.duplicate_buys)

    def record_research(self, journal, request):
        with self.changed:
            if (self.closed or self.result is None or self.state is None or
                    request.get("revision") != self.revision or self.result.get("hide_overlay") or
                    self.result.get("budget") is None or
                    self.result["advice"]["expires_ms"] <= time.monotonic()*1000):
                raise ValueError("请先确认当前行动前建议")
            manual = self.checkpoints[-1][0]
            confirmed = manual.get("shop_complete") is True
            fields = ("free_slots", "slots", "book", "life", "missing", "hidden", "key", "frog",
                      "refresh_cost", "pin_cost", "cleanse_price", "curses", "allied", "souvenir",
                      "route_locked", "locked_route_id", "book_delivered", "delivery_failed",
                      "teleported_hidden", "npc_observations", "stage")
            return journal.record(self.state, self.result, action=request.get("action"),
                                  slot_ids=request.get("slot_ids", []),
                                  opt_in=request.get("opt_in"), candidates_complete=confirmed,
                                  observed_context={key: manual[key] for key in fields if key in manual},
                                  snapshot=self.snapshot)

    def submit(self, data):
        revision = data["revision"]
        undo = data.get("undo") is True
        restored_input = None
        with self.changed:
            if type(revision) is not int or revision < 1:
                raise ValueError("无效版本号")
            if self.closed or revision <= self.revision:
                return {"stale": True}
            self.revision = revision
            previous = self.confirmed_state
            context = self.decision_context
            self.publish()  # 输入不完整或计算失败时也必须撤下旧卡片
            if undo:
                if len(self.checkpoints) < 2:
                    raise ValueError("没有上一份有效输入可撤销")
                saved, target, context = self.checkpoints[-2]
                data = deepcopy(saved)
                restored_input = deepcopy(saved)
                restored_input.update(revision=revision, shop_revision=previous.shop_revision+1)
                data.update(revision=revision, shop_revision=previous.shop_revision+1,
                            inventory=json.loads(json.dumps([asdict(item) for item in target.inventory])),
                            offers=json.loads(json.dumps([asdict(offer) for offer in target.offers])))
        if data.get("clear"):
            return {"revision": revision}
        generation = data.get("shop_revision", revision)
        if type(generation) is not int or generation < 0:
            raise ValueError("货架版本无效")
        incoming = from_manual(data, self.id, revision, self.snapshot_id, generation)
        if previous is not None and generation < previous.shop_revision:
            return {"stale": True}
        state, event = reconcile_manual(previous, incoming, data)
        result = plan(self.snapshot, data, run=state)
        result, next_context = integrated_decision(self.snapshot, data, state, result, context, recipe_graph=self.recipe_graph)
        advice = integrated_advice(state, result, data, int(time.monotonic()*1000)+30000)
        result.update(run_id=self.id, revision=revision, snapshot_id=self.snapshot_id, room=state.room,
                      shop_revision=generation, advice=asdict(advice),
                      manual_event=event_to_dict(event) if event is not None else None)
        with self.changed:
            if self.closed or revision != self.revision:
                return {"stale": True}
            self.confirmed_state = state
            self.decision_context = next_context
            if event is not None:
                self.events.append(event)
            if undo:
                self.checkpoints.pop()
                self.checkpoints.pop()
                result["restored_input"] = restored_input
            self.checkpoints.append((deepcopy(restored_input if undo else data), state, next_context))
            if len(self.checkpoints) > 100:
                del self.checkpoints[0]
            result["can_undo"] = len(self.checkpoints) > 1
            self.publish(state, result)
            return result


class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.runs = {}

    def start(self, snapshot):
        run = Run(snapshot)
        with self.lock:
            for key, old in list(self.runs.items()):
                if time.monotonic()-old.touched > 7200:
                    self.runs.pop(key).close()
            if len(self.runs) >= 64:
                raise ValueError("打开的对局过多，请关闭闲置页面")
            self.runs[run.id] = run
        return {"run_id": run.id, "snapshot_id": run.snapshot_id}

    def get(self, key, end=False):
        with self.lock:
            run = self.runs.get(key)
            if run is None:
                raise ValueError("本局已结束，请刷新控制台")
            if end:
                self.runs.pop(key).close()
            else:
                run.touched = time.monotonic()
            return run
