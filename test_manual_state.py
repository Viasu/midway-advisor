import json
import unittest

from midway.compat import from_manual
from midway.manual_state import reconcile_manual
from midway.state.events import event_from_dict, event_to_dict
from midway.state.reducer import active_inventory, make_initial_state, RunSession


def submit(previous=None, revision=1, generation=1, **kwargs):
    data = dict(dict(hero="sniper", room=6, gold=1900, owned=[], offers={}), **kwargs)
    incoming = from_manual(data, "run", revision, "snapshot", generation)
    return reconcile_manual(previous, incoming, data)


class ManualStateTests(unittest.TestCase):
    def test_inventory_identity_and_manual_correction(self):
        first, first_event = submit(owned=["Blade", "Bracer", "Blade"], offers={"Ballista": 1800})
        second, second_event = submit(first, 3, 2, owned=["Blade", "Blade", "Force Staff"])
        self.assertEqual([i.uid for i in second.inventory[:2]],
                         [first.inventory[i].uid for i in (0, 2)])
        self.assertNotIn(second.inventory[2].uid, {i.uid for i in first.inventory})
        self.assertEqual(second.gold, 1900)
        self.assertEqual(second.offers, ())
        self.assertEqual(second.revision, 3)
        replay = RunSession(make_initial_state("run", "snapshot"))
        for event in (first_event, second_event):
            restored = event_from_dict(json.loads(json.dumps(event_to_dict(event))))
            self.assertTrue(replay.apply(restored).applied)
        self.assertEqual(replay.state.inventory, second.inventory)
        self.assertEqual(replay.state.gold, second.gold)

    def test_stale_revision_and_shop_generation(self):
        first, _ = submit(revision=2, generation=2, owned=["Blade"])
        self.assertEqual(submit(first, 1, 2), (first, None))
        self.assertEqual(submit(first, 3, 1), (first, None))

    def test_detailed_inventory_and_pending_return(self):
        inventory = [dict(uid="blade", entity_id="Blade", location="stash", due_room=6),
                     dict(uid="bracer", entity_id="Bracer", location="backpack", slot=1)]
        first, _ = submit(inventory=inventory, frog=True, key=True, life=800)
        self.assertEqual([i.uid for i in active_inventory(first)], ["bracer"])
        self.assertEqual(first.pending[0].target_uid, "blade")
        self.assertTrue(first.frog_used)
        self.assertTrue(first.has_book)
        self.assertEqual(first.life_price, 800)
        inventory[0].update(location="main", due_room=None)
        second, _ = submit(first, 2, inventory=inventory)
        self.assertEqual(second.pending, ())
        self.assertEqual(len(active_inventory(second)), 2)
        self.assertIsNone(second.life_price)

    def test_reject_duplicate_ids(self):
        with self.assertRaises(ValueError):
            submit(inventory=[dict(uid="blade", entity_id="Blade")] * 2)

    def test_offer_details_and_validation(self):
        offer = dict(slot_id="s1", entity_id="Blade", price=150, pinned=True,
                     already_discounted=True, actions=["buy", "pin"], augments=["Bonus"])
        state, _ = submit(offers=[offer])
        self.assertTrue(state.offers[0].pinned)
        self.assertTrue(state.offers[0].already_discounted)
        self.assertEqual(state.offers[0].actions, ("buy", "pin"))
        self.assertEqual(state.offers[0].augments, ("Bonus",))
        with self.assertRaises(ValueError):
            submit(offers=[dict(offer, pinned="yes")])
