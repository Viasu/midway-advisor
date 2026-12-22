import copy
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from engine import plan
from midway.service import Run, Sessions
from sync_data import read

DATA = read()


def sample(revision=1, **kwargs):
    return dict(dict(hero="sniper", room=6, revision=revision, gold=1900,
                     offers={"Ballista": 1800}), **kwargs)


class RunTests(unittest.TestCase):
    def test_r13_budget(self):
        run = Run(DATA)
        result = run.submit(sample(room=13, missing=True, life=800))
        self.assertEqual(result["advice"]["balance"], 1100)
        self.assertIn("差 700", result["advice"]["reason"])
        self.assertEqual(run.state.gold, 1900)
        self.assertEqual(run.submit(sample(2, room=13))["advice"]["balance"], 100)

    def test_unknown_is_distinct_from_zero(self):
        run = Run(DATA)
        self.assertEqual(run.submit(sample(gold=None))["advice"]["action"], "确认预算")
        self.assertIsNone(run.state.gold)
        self.assertIn("差 1800", run.submit(sample(2, gold=0))["advice"]["action"])
        self.assertEqual(run.submit(sample(3, offers={"Ballista":None}))["advice"]["action"], "确认价格")
        self.assertEqual(run.submit(sample(4, offers={"Ballista":0}))["advice"]["balance"], 1900)

    def test_duplicate_items_and_slots(self):
        offers = [dict(slot_id=k, entity_id="Ballista", price=p) for k,p in [("a",2000),("b",900)]]
        run = Run(DATA)
        d = run.submit(sample(offers=offers, owned=["Blade", "Blade"]))
        self.assertEqual([x["slot_id"] for x in d["choices"]], ["b","a"])
        self.assertEqual(len({x.uid for x in run.state.inventory}), 2)
        self.assertEqual(d["advice"]["target_id"], "b")
        with self.assertRaises(ValueError):
            run.submit(sample(2, offers=offers*2))
        self.assertIsNone(run.watch(-1)["result"])

    def test_delayed_calculation(self):
        run = Run(DATA)
        started, release = threading.Event(), threading.Event()

        def delayed(snapshot, data, **kw):
            if data["revision"] == 1:
                started.set()
                self.assertTrue(release.wait(3))
            return plan(snapshot, data, **kw)

        with patch("midway.service.plan", delayed), ThreadPoolExecutor(1) as pool:
            future = pool.submit(run.submit, sample())
            try:
                self.assertTrue(started.wait(3))
                run.submit(sample(2, offers={}))
            finally:
                release.set()
            self.assertTrue(future.result()["stale"])
        self.assertTrue(run.submit(sample())["stale"])
        self.assertEqual(run.watch(-1)["result"]["choices"], [])

    def test_snapshot_and_reset(self):
        sessions = Sessions()
        old = sessions.get(sessions.start(DATA)["run_id"])
        updated = copy.deepcopy(DATA)
        updated["heroes"]["sniper"]["ms"]["date"] = "new"
        new = sessions.get(sessions.start(updated)["run_id"])
        self.assertNotEqual(old.snapshot_id, new.snapshot_id)
        self.assertNotEqual(old.submit(sample())["dates"], new.submit(sample())["dates"])
        sessions.get(old.id, end=True)
        self.assertTrue(old.watch(-1)["closed"])
        self.assertIsNone(old.state)
        self.assertIsNotNone(new.state)

    def test_clear_and_expiry(self):
        run = Run(DATA)
        run.submit(sample())
        run.renew(1)
        self.assertEqual(run.revision, 1)
        with patch("midway.service.time.monotonic", return_value=10**12):
            self.assertIsNone(run.watch(-1)["result"])
        run.submit(dict(revision=2, clear=True))
        run.renew(1)
        self.assertIsNone(run.watch(-1)["result"])

    def test_slots_unknown_vs_zero_and_validation(self):
        omitted = plan(DATA, dict(hero="sniper", room=12, frog=False))
        self.assertIn("未填写目标装空孔，请核对是否为超绝蛙留孔。", omitted["messages"])
        self.assertNotIn("载体无空孔，先查替代装或拆解。", omitted["messages"])
        explicit_none = plan(DATA, dict(hero="sniper", room=12, frog=False, slots=None))
        self.assertIn("未填写目标装空孔，请核对是否为超绝蛙留孔。", explicit_none["messages"])
        zero = plan(DATA, dict(hero="sniper", room=12, frog=False, slots=0))
        self.assertIn("载体无空孔，先查替代装或拆解。", zero["messages"])
        positive = plan(DATA, dict(hero="sniper", room=12, frog=False, slots=1))
        self.assertIn("为超绝蛙保留兼容空孔。", positive["messages"])
        for bad in (-1, "x", True):
            with self.assertRaises(ValueError):
                plan(DATA, dict(hero="sniper", room=12, slots=bad))

    def test_owned_item_never_outranks_unowned_target(self):
        run = Run(DATA)
        offers = {"Daedalus": 1800, "Ballista": 1800, "Mystery": 1800}
        res = run.submit(sample(1, gold=100, owned=["Daedalus"], offers=offers))
        self.assertEqual([c["entity_id"] for c in res["choices"]], ["Ballista", "Mystery", "Daedalus"])
        self.assertTrue(res["advice"]["action"].startswith("留钱"))
        self.assertEqual(res["advice"]["target_id"], res["choices"][0]["slot_id"])
        res_unknown = run.submit(sample(2, gold=None, owned=["Daedalus"], offers=offers))
        self.assertEqual([c["entity_id"] for c in res_unknown["choices"]], ["Ballista", "Mystery", "Daedalus"])
        self.assertEqual(res_unknown["advice"]["action"], "确认预算")

    def test_r1_hidden_book_reserve(self):
        run = Run(DATA)
        no_gold = run.submit(sample(1, room=1, difficulty=6, hidden=True, key=False, gold=None, book=800))
        self.assertEqual(no_gold["advice"]["action"], "确认拉比克的书预算")
        self.assertIsNone(no_gold["advice"]["balance"])
        no_book = run.submit(sample(2, room=1, difficulty=6, hidden=True, key=False, gold=1000, book=None))
        self.assertEqual(no_book["advice"]["action"], "确认拉比克的书预算")
        self.assertIsNone(no_book["advice"]["balance"])
        short = run.submit(sample(3, room=1, difficulty=6, hidden=True, key=False, gold=500, book=800))
        self.assertEqual(short["advice"]["action"], "留书钱还差 300 金")
        self.assertEqual(short["advice"]["cost"], 800)
        self.assertIsNone(short["advice"]["balance"])
        enough = run.submit(sample(4, room=1, difficulty=6, hidden=True, key=False, gold=1200, book=800))
        self.assertEqual(enough["advice"]["action"], "先留书钱")
        self.assertEqual(enough["advice"]["cost"], 800)
        self.assertEqual(enough["advice"]["balance"], 400)
        self.assertIn("Ballista", enough["advice"]["reason"])
        has_key = run.submit(sample(5, room=1, difficulty=6, hidden=True, key=True, gold=2600, book=800))
        self.assertIn("可买", has_key["advice"]["action"])
