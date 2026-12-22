import unittest

from midway.data.research_evaluation import compare_predictions, split_report


def record(record_id, day):
    return dict(record_id=record_id, recorded_at=f"2026-12-{day:02}T00:00:00+00:00",
                selected=dict(action="buy", slot_ids=["s1"]),
                pre_action=dict(offers=[dict(slot_id="s1", actions=["buy"])]))


class ResearchEvaluationTests(unittest.TestCase):
    def test_match_split_and_agreement(self):
        report = dict(matched=[
            dict(match_id="1", won=False, records=[record("a", 1)]),
            dict(match_id="2", won=True, records=[record("b", 2), record("c", 4)]),
            dict(match_id="3", won=True, records=[record("d", 4)]),
            dict(match_id="3", won=True, records=[record("e", 5)]),
        ])
        split = split_report(report, "2026-12-03")
        self.assertEqual([g["match_id"] for g in split["boundary_excluded"]], ["2"])
        result = compare_predictions(report, "2026-12-03", dict(rules={
            "a": dict(action="buy", slot_ids=["s1"]),
            "d": dict(action="buy", slot_ids=["s1"]),
            "e": dict(action="buy", slot_ids=["unknown"]),
        }))
        stats = result["strategies"]["rules"]
        self.assertEqual(stats["eligible_actions"], 2)
        self.assertEqual(stats["agreement"], 1)
        self.assertEqual(stats["coverage"], 0.5)
        self.assertEqual(stats["invalid_predictions"], 1)
        self.assertEqual(stats["agreed_match_wins"], 1)
        self.assertIsNone(result["strategies"]["rules_sites"]["agreement"])

    def test_empty_data_does_not_create_rates(self):
        result = compare_predictions({"matched": []}, "2026-12-03", {})
        self.assertIsNone(result["strategies"]["rules_sites_history"]["coverage"])
