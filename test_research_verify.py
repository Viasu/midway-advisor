import copy
import unittest

from midway.data.research_verify import verify_journal


class ResearchVerificationTests(unittest.TestCase):
    def setUp(self):
        self.record = dict(record_id="a", match_id="123", won=True, candidates_complete=True,
                           pre_action=dict(run_id="local", hero="sniper", gold=100,
                                           offers=[dict(price=0)]))
        self.confirmation = dict(slot=0, patch=55, verified_mode=True, verified_player=True,
                                 verified_patch=True, verified_before=True)
        self.matches = {"123": dict(match_id=123, game_mode=19, lobby_type=12, human_players=4,
                                    patch=55, radiant_win=True, players=[dict(player_slot=0, hero_id=35)])}

    def verify(self, rows, confirmations=None):
        return verify_journal(rows, confirmations or {"local": self.confirmation},
                              matches=self.matches, hero_ids={"sniper": 35})

    def test_multiple_actions_grouped_as_one_match(self):
        result = self.verify([self.record, dict(self.record, record_id="b")])
        self.assertEqual(result["matched_matches"], 1)
        self.assertEqual(result["matched_actions"], 2)
        self.assertEqual(result["rejected"], [])

    def test_missing_price_and_conflicting_outcome_are_excluded(self):
        unknown = copy.deepcopy(self.record)
        unknown["pre_action"]["offers"][0]["price"] = None
        result = self.verify([unknown, dict(self.record, record_id="b", won=False)])
        self.assertEqual(result["matched_actions"], 0)
        self.assertEqual(len(result["excluded_by_reason"]), 2)

    def test_duplicate_player_slot_with_two_local_runs_is_rejected(self):
        duplicate = dict(self.record, record_id="b", pre_action=dict(self.record["pre_action"], run_id="other"))
        result = self.verify([self.record, duplicate], {"local": self.confirmation, "other": self.confirmation})
        self.assertEqual(result["matched_matches"], 0)
        self.assertEqual(len(result["rejected"]), 2)
