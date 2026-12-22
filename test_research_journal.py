import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from midway.compat import from_manual
from midway.data.research import ResearchJournal
from midway.manual_state import reconcile_manual


def confirmed(run_id="run", revision=1):
    data = dict(hero="sniper", room=6, gold=1900, owned=["Bracer"], offers=[
        dict(slot_id="a", entity_id="Ballista", price=1800, actions=["buy", "pin"]),
        dict(slot_id="b", entity_id="Ballista", price=None),
    ])
    incoming = from_manual(data, run_id, revision, "snapshot", 1)
    state, _ = reconcile_manual(None, incoming, data)
    result = {k: getattr(state, k) for k in ("run_id", "revision", "shop_revision", "snapshot_id", "room")}
    result["choices"] = [dict(slot_id="a", decision="购买参考")]
    return state, result


class ResearchJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "research-journal.json"
        self.store = ResearchJournal(self.path)

    def record(self, run_id="run", revision=1, **kwargs):
        args = dict(action="buy", slot_ids=["a"], opt_in=True, candidates_complete=True)
        args.update(kwargs)
        return self.store.record(*confirmed(run_id, revision), **args)

    def test_explicit_only_and_complete_slots(self):
        self.assertEqual(self.store.read(), [])
        self.assertFalse(self.path.exists())
        for args in ({"opt_in": False}, {"candidates_complete": False}, {"slot_ids": ["missing"]},
                     {"action": "pin", "slot_ids": ["b"]}):
            with self.assertRaises(ValueError):
                self.record(**args)
        self.assertFalse(self.path.exists())
        row = self.record()
        self.assertEqual([o["slot_id"] for o in row["pre_action"]["offers"]], ["a", "b"])
        self.assertIsNone(row["pre_action"]["offers"][1]["price"])
        self.assertEqual(row["pre_action"]["gold"], 1900)
        self.assertEqual(row["pre_action"]["inventory"][0]["entity_id"], "Bracer")
        self.assertIsNone(row["won"])
        self.assertEqual(self.record(), row)
        with self.assertRaises(ValueError):
            self.record(action="skip", slot_ids=[])

    def test_stale_result_and_no_writes(self):
        state, result = confirmed()
        result["revision"] = 2
        with self.assertRaises(ValueError):
            self.store.record(state, result, action="skip", opt_in=True, candidates_complete=True)
        self.assertFalse(self.path.exists())

    def test_match_association_is_explicit_manual_and_conflict_checked(self):
        self.record()
        self.record(revision=2)
        with self.assertRaises(ValueError):
            self.store.associate_run("run", match_id=123)
        rows = self.store.associate_run("run", match_id=123, opt_in=True)
        self.assertEqual([row["match_id"] for row in rows], ["123", "123"])
        self.assertTrue(all(row["won"] is None for row in rows))
        rows = self.store.associate_run("run", match_id="123", won=False, opt_in=True)
        self.assertTrue(all(row["won"] is False for row in rows))
        with self.assertRaises(ValueError):
            self.store.associate_run("run", match_id="123", won=True, opt_in=True)
        with self.assertRaises(ValueError):
            self.record(revision=3)

    def test_concurrent_writes_and_failed_write_no_clobber(self):
        def record_with_separate_store(n):
            store = ResearchJournal(self.path)
            return store.record(*confirmed(run_id=f"run{n}"), action="buy", slot_ids=["a"],
                                opt_in=True, candidates_complete=True)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(record_with_separate_store, range(10)))
        self.assertEqual(len(self.store.read()), 10)
        content = self.path.read_bytes()
        with patch("midway.data.research.atomic_write_json", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError):
                self.record(run_id="different")
        self.assertEqual(self.path.read_bytes(), content)
        self.path.write_text(json.dumps({"schema_version": 1, "records": [None]}), encoding="utf8")
        with self.assertRaises(ValueError):
            self.record()
        self.assertEqual(json.loads(self.path.read_text(encoding="utf8"))["records"], [None])
