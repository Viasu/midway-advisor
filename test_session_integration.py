import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import app
from midway.data.research import ResearchJournal
from midway.engine.recipes import RecipeGraph, default_recipe_graph
from midway.service import Run, Sessions
from sync_data import read
from test_recipe_profile import BUNDLED_PROFILE


def sample(revision, **changes):
    return dict(dict(hero="sniper", room=6, revision=revision, shop_revision=revision,
                     gold=1900, free_slots=2, owned=["Dragon Lance"],
                     offers=[dict(slot_id="s1", entity_id="Ballista", price=1800)]), **changes)


class SessionIntegrationTests(unittest.TestCase):
    def test_confirmed_boss_shop_uses_actual_scroll_price_and_requires_parts(self):
        with patch.dict("os.environ", MIDWAY_RECIPE_PROFILE=str(BUNDLED_PROFILE)):
            run = Run(read())
        data = sample(1, hero="void-spirit", room=9, gold=2100, free_slots=0,
                      owned=["散华", "吸血鬼獠牙"], offers={"骑士剑卷轴": 750})
        self.assertIsNone(run.submit(data)["budget"])
        actual_shop = data | dict(stage="shop", revision=2, shop_revision=2)
        opening = run.submit(actual_shop)
        craft = opening["budget"]["primary"]
        self.assertEqual((craft["steps"][0]["kind"], craft["steps"][0]["target_id"]),
                         ("craft", "paladin_sword"))
        self.assertEqual((craft["total_cost"], craft["remaining_gold"], craft["remaining_slots"]),
                         (750, 1350, 1))
        missing_parts = run.submit(actual_shop | dict(revision=3, shop_revision=3, owned=[], free_slots=1))
        budget = missing_parts["budget"]
        self.assertFalse(any(step["slot_id"] == "s1" and step["kind"] in {"buy", "craft"}
                             for plan in (budget["primary"], *budget["alternatives"]) for step in plan["steps"]))
        fighting = run.submit(actual_shop | dict(stage="combat", revision=4, shop_revision=4))
        self.assertIsNone(fighting["budget"])
        self.assertTrue(fighting["hide_overlay"])

    def test_recipe_catalog_fixed_for_the_active_run(self):
        baseline = default_recipe_graph()
        replacement = RecipeGraph()
        with patch("midway.service.default_recipe_graph", return_value=baseline):
            run = Run(read())
        first = run.submit(sample(1))
        with patch("midway.service.default_recipe_graph", return_value=replacement):
            second = run.submit(sample(2))
            new_run = Run(read())
        self.assertEqual(first["recipe_catalog_id"], second["recipe_catalog_id"])
        self.assertNotEqual(first["recipe_catalog_id"], new_run.submit(sample(1))["recipe_catalog_id"])

    def test_manual_corrections_undo_and_replay(self):
        run = Run(read())
        first = run.submit(sample(1))
        uid = run.state.inventory[0].uid
        self.assertIn("budget", first)
        self.assertIn("build", first)
        self.assertEqual(first["manual_event"]["event_type"], "ManualOverride")
        run.submit(sample(2, owned=[], gold=900, offers=[]))
        self.assertEqual(run.state.gold, 900)
        restored = run.submit(dict(revision=3, undo=True))
        self.assertEqual(run.state.inventory[0].uid, uid)
        self.assertEqual(run.state.gold, 1900)
        self.assertEqual(restored["restored_input"]["owned"], ["Dragon Lance"])
        self.assertEqual(run.state.shop_revision, 3)
        self.assertFalse(restored["can_undo"])
        audit = run.history()
        self.assertEqual(audit["applied"], 3)
        self.assertEqual(audit["rejected"], 0)
        self.assertEqual(audit["mis_deductions"], 0)

    def test_unconfirmed_slots_and_battle_do_not_offer_purchase(self):
        run = Run(read())
        result = run.submit(sample(1, free_slots=None))
        self.assertEqual(result["advice"]["action"], "确认装备空位")
        result = run.submit(sample(2, stage="combat"))
        self.assertTrue(result["hide_overlay"])
        self.assertIsNone(result["budget"])
        self.assertEqual(result["choices"], [])
        self.assertEqual(result["advice"]["action"], "建议已收起")

    def test_only_explicit_buyable_offers_are_ranked(self):
        run = Run(read())
        result = run.submit(sample(1, offers=[dict(slot_id="s1", entity_id="Ballista", price=100, actions=["pin"])]))
        self.assertEqual(result["choices"], [])
        self.assertFalse(any(step["slot_id"] == "s1" for step in result["budget"]["primary"]["steps"]))

    def test_http_current_research_opt_in_and_history(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with tempfile.TemporaryDirectory() as directory:
            journal = ResearchJournal(Path(directory) / "research.json")
            with patch.object(app, "sessions", Sessions()), patch.object(app, "research", journal), \
                    app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                base = f"http://127.0.0.1:{server.server_port}"

                def post(route, body):
                    request = urllib.request.Request(base + route, json.dumps(body).encode(),
                                                     {"Content-Type": "application/json"})
                    with opener.open(request, timeout=5) as response:
                        return json.load(response)

                try:
                    run_id = post("/run", {})["run_id"]
                    first = post("/plan", sample(1, run_id=run_id))
                    self.assertIn("budget", first)
                    action = dict(run_id=run_id, revision=1, action="buy", slot_ids=["s1"], opt_in=True)
                    self.assertIn("error", post("/research/record", action))
                    self.assertFalse(journal.path.exists())
                    self.assertFalse((journal.path.parent / "research-snapshots").exists())
                    second = post("/plan", sample(2, run_id=run_id, shop_complete=True))
                    self.assertEqual(second["revision"], 2)
                    self.assertIn("error", post("/research/record", dict(action, revision=2, opt_in=False)))
                    self.assertIn("record_id", post("/research/record", dict(action, revision=2)))
                    archived = journal.path.parent / "research-snapshots" / (second["snapshot_id"] + ".json")
                    self.assertTrue(archived.is_file())
                    self.assertEqual(post("/history", dict(run_id=run_id))["applied"], 2)
                    self.assertEqual(post("/research/associate", dict(run_id=run_id, match_id="123", won=True, opt_in=True))["associated"], 1)
                    self.assertEqual(journal.read()[0]["pre_action"]["gold"], 1900)
                    self.assertEqual(journal.read()[0]["match_id"], "123")
                finally:
                    server.shutdown()


if __name__ == "__main__":
    unittest.main()
