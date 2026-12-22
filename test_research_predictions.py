import copy
import json
from pathlib import Path
import unittest

from midway.data.research_predictions import generate_predictions, snapshot_identity
from midway.state.events import state_to_dict
from test_research_journal import confirmed


class ResearchPredictionTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = json.loads(Path(__file__).with_name("seed.json").read_text(encoding="utf8"))
        state, _ = confirmed()
        self.state = state_to_dict(state)
        self.state["snapshot_id"] = snapshot_identity(self.snapshot)
        self.state["offers"][1]["price"] = 1800

    def row(self, rid, match, day, slot, won, *, association_day=None, patch=7):
        return dict(match_id=match, won=won, patch=patch, records=[dict(
            record_id=rid, recorded_at=f"2026-12-{day:02}T12:00:00+00:00",
            associated_at=f"2026-12-{association_day or day:02}T18:00:00+00:00",
            candidates_complete=True, pre_action=copy.deepcopy(self.state),
            observed_context=dict(free_slots=2, curses=[]), selected=dict(action="buy", slot_ids=[slot]))])

    def test_snapshot_provenance_and_unknown_context(self):
        future = self.row("future", "1", 19, "a", False)
        current = self.row("current", "2", 22, "a", True)
        missing = self.row("missing", "3", 22, "a", True)
        missing["records"][0]["observed_context"].pop("free_slots")
        result = generate_predictions(dict(matched=[future, current, missing]), "2026-12-18", [self.snapshot])
        self.assertIn("future", result["rules"])
        self.assertNotIn("future", result["rules_sites"])
        self.assertIn("current", result["rules_sites"])
        self.assertNotIn("missing", result["rules"])
        self.assertEqual(result["rules_sites"]["current"], result["rules_sites_history"]["current"])

    def test_history_requires_distinct_training_matches_and_pre_cutoff_association(self):
        test = self.row("held", "99", 23, "b", True)
        training = [self.row(f"a{n}", f"a{n}", 21, "a", False) for n in range(40)]
        training += [self.row(f"b{n}", f"b{n}", 21, "b", True) for n in range(40)]
        # Distinct held-out action choices and outcomes are never training evidence.
        report = dict(matched=[*training, test])
        result = generate_predictions(report, "2026-12-22", [self.snapshot])
        self.assertEqual(result["rules_sites"]["held"]["slot_ids"], ["a"])
        self.assertEqual(result["rules_sites_history"]["held"]["slot_ids"], ["b"])
        late = copy.deepcopy(report)
        for group in late["matched"][:80]:
            group["records"][0]["associated_at"] = "2026-12-23T00:00:00+00:00"
        late_result = generate_predictions(late, "2026-12-22", [self.snapshot])
        self.assertEqual(late_result["rules_sites_history"]["held"]["slot_ids"], ["a"])
        duplicates = copy.deepcopy(report)
        for group in duplicates["matched"][40:80]:
            group["match_id"] = "b-one-match"
        duplicate_result = generate_predictions(duplicates, "2026-12-22", [self.snapshot])
        self.assertEqual(duplicate_result["rules_sites_history"]["held"]["slot_ids"], ["a"])
