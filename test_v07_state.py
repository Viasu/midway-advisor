import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from midway.domain import Advice, ItemInstance, Observation, Offer, PendingCheck, RunState
from midway.state import (
    AdviceShown,
    CurseApplied,
    CurseCleansed,
    FrogUsed,
    GoldUpdated,
    HeroHovered,
    HeroLocked,
    ItemBought,
    ItemEquipped,
    ItemReturned,
    ItemStashed,
    LivesUpdated,
    ManualOverride,
    OfferDisappeared,
    OfferPinned,
    OfferSeen,
    RoomChanged,
    RunRestarted,
    RunSession,
    ShopRefreshed,
    StateStore,
    active_inventory,
    backpack_inventory,
    backup_before_migrate,
    event_from_dict,
    event_to_dict,
    main_inventory,
    make_initial_state,
    replay_events,
    stashed_inventory,
)


class DomainCompatTests(unittest.TestCase):
    def test_positional_backward_compatibility(self):
        offer = Offer(1, "s1", "Ballista", 1800)
        self.assertEqual((offer.shop_revision, offer.slot_id, offer.entity_id, offer.price), (1, "s1", "Ballista", 1800))
        self.assertFalse(offer.already_discounted)

        item = ItemInstance("i1", "Bracer")
        self.assertEqual((item.uid, item.entity_id, item.location, item.slot, item.socket_capacity), ("i1", "Bracer", "main", None, 0))
        self.assertEqual((item.augments, item.negative_effects, item.due_room), ((), (), None))

        state = RunState("r1", 1, "snap1", 1, "sniper", (), 5, 6, "shop", 1900, (item,), (offer,))
        self.assertEqual((state.scene, state.hover_hero, state.frog_used, state.has_book), ("hero", None, False, False))
        self.assertIsNone(state.life_price)
        self.assertIsNone(state.refresh_cost)

        pending = PendingCheck(kind="verify_purchase", description="check s1", slot_id="s1")
        obs = Observation(frame_id=10, scene="shop", field="gold", value=None)
        self.assertEqual(pending.slot_id, "s1")
        self.assertIsNone(obs.value)


class HeroLifecycleAndRestartTests(unittest.TestCase):
    def test_hover_sniper_then_lock_legion_clears_old_build(self):
        init = make_initial_state("run-1", "snap-1", hero="sniper", difficulty=6)
        session = RunSession(init, config={"hotkey": "Ctrl+Alt+H", "lang": "zh-CN"})

        # Build up old state under sniper before switching
        session.apply(GoldUpdated(1500, event_id="e1", run_id="run-1", dedup_key="k1"))
        session.apply(
            ItemBought(
                "u1",
                "Dragon Lance",
                slot_id="s1",
                paid_price=500,
                event_id="e2",
                run_id="run-1",
                dedup_key="k2",
            )
        )
        session.apply(CurseApplied("clockwerk_curse", event_id="e3", run_id="run-1", dedup_key="k3"))
        session.apply(
            ManualOverride(
                {"route": "hidden", "has_book": True},
                event_id="e4",
                run_id="run-1",
                dedup_key="k4",
            )
        )

        # Hover sniper does not overwrite locked state or add phantom items
        res_hover = session.apply(
            HeroHovered(
                "sniper",
                event_id="e5",
                run_id="run-1",
                dedup_key="k5",
                frame_id=10,
                source="vision",
            )
        )
        self.assertTrue(res_hover.applied)
        self.assertEqual(session.state.hover_hero, "sniper")
        self.assertEqual(len(session.state.inventory), 1)

        # Lock legion-commander clears hover & old build completely
        res_lock = session.apply(
            HeroLocked(
                "legion-commander",
                event_id="e6",
                run_id="run-1",
                dedup_key="k6",
                frame_id=11,
                source="vision",
            )
        )
        self.assertTrue(res_lock.applied)
        self.assertEqual(session.state.hero, "legion-commander")
        self.assertIsNone(session.state.hover_hero)
        self.assertEqual(session.state.inventory, ())
        self.assertEqual(session.state.offers, ())
        self.assertEqual(session.state.effects, ())
        self.assertEqual(session.state.pending, ())
        self.assertIsNone(session.state.route)
        self.assertIsNone(session.state.gold)
        self.assertFalse(session.state.has_book)
        self.assertFalse(session.state.frog_used)

    def test_run_restart_clears_state_and_keeps_config(self):
        init = make_initial_state("run-a", "snap-1", difficulty=7, depth=2)
        session = RunSession(init, config={"hotkey": "Ctrl+Alt+H", "overlay_opacity": 0.9})

        session.apply(HeroLocked("sniper", event_id="e1", run_id="run-a", dedup_key="k1"))
        session.apply(GoldUpdated(2200, event_id="e2", run_id="run-a", dedup_key="k2"))
        session.apply(
            ItemBought("u1", "Bracer", paid_price=400, event_id="e3", run_id="run-a", dedup_key="k3")
        )
        session.apply(CurseApplied("eldritch_curse", event_id="e4", run_id="run-a", dedup_key="k4"))
        session.apply(FrogUsed(event_id="e5", run_id="run-a", dedup_key="k5"))
        session.apply(
            ManualOverride(
                {"route": "hidden", "has_book": True},
                event_id="e6",
                run_id="run-a",
                dedup_key="k6",
            )
        )

        res = session.apply(
            RunRestarted(
                "run-b",
                keep_config=True,
                event_id="e7",
                run_id="run-a",
                dedup_key="k7",
            )
        )
        self.assertTrue(res.applied)
        st = session.state
        self.assertEqual(st.run_id, "run-b")
        self.assertEqual(st.revision, 0)
        self.assertIsNone(st.gold)
        self.assertEqual(st.inventory, ())
        self.assertEqual(st.offers, ())
        self.assertEqual(st.effects, ())
        self.assertEqual(st.pending, ())
        self.assertIsNone(st.route)
        self.assertFalse(st.has_book)
        self.assertFalse(st.frog_used)
        # User config & run config preserved
        self.assertEqual(st.difficulty, 7)
        self.assertEqual(st.depth, 2)
        self.assertEqual(session.config, {"hotkey": "Ctrl+Alt+H", "overlay_opacity": 0.9})

        # Old run events are isolated and rejected
        leak_attempt = session.apply(
            GoldUpdated(9999, event_id="e8", run_id="run-a", dedup_key="k8")
        )
        self.assertFalse(leak_attempt.applied)
        self.assertEqual(leak_attempt.status, "cross_run_dropped")
        self.assertIsNone(session.state.gold)


class DuplicateItemsAndPinnedRefreshTests(unittest.TestCase):
    def test_two_same_name_bracers_and_independent_pinned_offer_refresh(self):
        init = make_initial_state("run-dup", "snap-1", hero="sniper")
        session = RunSession(init)
        session.apply(GoldUpdated(2000, event_id="e1", run_id="run-dup", dedup_key="k1"))

        # Buy two identically named Bracers with distinct uids
        r1 = session.apply(
            ItemBought(
                "bracer-1",
                "Bracer",
                paid_price=500,
                location="main",
                slot=0,
                event_id="e2",
                run_id="run-dup",
                dedup_key="k2",
            )
        )
        r2 = session.apply(
            ItemBought(
                "bracer-2",
                "Bracer",
                paid_price=500,
                location="backpack",
                slot=0,
                event_id="e3",
                run_id="run-dup",
                dedup_key="k3",
            )
        )
        self.assertTrue(r1.applied and r2.applied)
        self.assertEqual(len(session.state.inventory), 2)
        self.assertEqual([i.entity_id for i in session.state.inventory], ["Bracer", "Bracer"])
        self.assertEqual({i.uid for i in session.state.inventory}, {"bracer-1", "bracer-2"})
        self.assertEqual(len(main_inventory(session.state)), 1)
        self.assertEqual(len(backpack_inventory(session.state)), 1)

        # Two identically named offers with different discounts/augments
        o1 = Offer(
            shop_revision=1,
            slot_id="s1",
            entity_id="Bracer",
            price=400,
            source="vision",
            augments=("atk+10",),
            pinned=False,
            already_discounted=True,
        )
        o2 = Offer(
            shop_revision=1,
            slot_id="s2",
            entity_id="Bracer",
            price=600,
            source="vision",
            augments=("hp+200",),
            pinned=False,
            already_discounted=False,
        )
        session.apply(
            OfferSeen(
                (o1, o2),
                refresh_cost=75,
                event_id="e4",
                run_id="run-dup",
                dedup_key="k4",
                shop_revision=1,
                frame_id=10,
                source="vision",
            )
        )
        # Pin only s1 (the discounted atk+10 instance)
        pin_res = session.apply(
            OfferPinned("s1", True, event_id="e5", run_id="run-dup", dedup_key="k5")
        )
        self.assertTrue(pin_res.applied)
        offers_by_slot = {o.slot_id: o for o in session.state.offers}
        self.assertTrue(offers_by_slot["s1"].pinned)
        self.assertFalse(offers_by_slot["s2"].pinned)

        # Refresh shop: s1 pinned instance MUST survive with exact price/augments/discount!
        new_s1_collision = Offer(2, "s1", "RandomJunk", 999, source="vision")
        new_s2 = Offer(2, "s2", "Dragon Lance", 1400, source="vision")
        ref_res = session.apply(
            ShopRefreshed(
                (new_s1_collision, new_s2),
                paid_cost=75,
                refresh_cost=100,
                event_id="e6",
                run_id="run-dup",
                dedup_key="k6",
                shop_revision=2,
                frame_id=20,
                source="vision",
            )
        )
        self.assertTrue(ref_res.applied)
        self.assertEqual(session.state.gold, 925)
        self.assertEqual(session.state.shop_revision, 2)
        self.assertEqual(session.state.refresh_cost, 100)
        by_slot = {o.slot_id: o for o in session.state.offers}
        self.assertEqual(by_slot["s1"].entity_id, "Bracer")
        self.assertEqual(by_slot["s1"].price, 400)
        self.assertEqual(by_slot["s1"].augments, ("atk+10",))
        self.assertTrue(by_slot["s1"].already_discounted)
        self.assertTrue(by_slot["s1"].pinned)
        self.assertEqual(by_slot["s2"].entity_id, "Dragon Lance")


class SeenVsBoughtAndDedupTests(unittest.TestCase):
    def test_offer_disappeared_and_advice_never_deduct_gold_or_add_inventory(self):
        init = make_initial_state("run-buy", "snap-1", hero="sniper", room=13, phase="shop", scene="shop")
        session = RunSession(init)
        session.apply(GoldUpdated(1900, event_id="e1", run_id="run-buy", dedup_key="k1"))
        session.apply(
            OfferSeen(
                (Offer(1, "s2", "ballista_scroll", 1800, source="vision"),),
                event_id="e2",
                run_id="run-buy",
                dedup_key="k2",
                shop_revision=1,
                frame_id=5,
                source="vision",
            )
        )

        # AdviceShown must NEVER mutate gold or inventory
        adv = Advice(
            run_id="run-buy",
            revision=session.state.revision,
            shop_revision=1,
            scene="shop",
            action="可合弩炮",
            target_id="s2",
            cost=1800,
            balance=100,
            reason="余 100 金",
            expires_ms=999999,
        )
        rev_before_advice = session.state.revision
        res_adv = session.apply(AdviceShown(adv, event_id="e3", run_id="run-buy", dedup_key="k3"))
        self.assertTrue(res_adv.applied)
        self.assertEqual(session.state.gold, 1900)
        self.assertEqual(session.state.inventory, ())
        self.assertEqual(session.state.revision, rev_before_advice)

        # OfferDisappeared alone creates PendingCheck and NEVER deducts gold or adds item
        res_dis = session.apply(
            OfferDisappeared(
                "s2",
                "ballista_scroll",
                event_id="e4",
                run_id="run-buy",
                dedup_key="k4",
                frame_id=6,
                source="vision",
            )
        )
        self.assertTrue(res_dis.applied)
        self.assertEqual(session.state.gold, 1900)
        self.assertEqual(session.state.inventory, ())
        self.assertEqual(session.state.offers, ())
        self.assertEqual(len(session.state.pending), 1)
        self.assertEqual(session.state.pending[0].kind, "verify_purchase")
        self.assertEqual(session.state.pending[0].slot_id, "s2")

        # Uncorroborated ItemBought is rejected
        res_uncorrob = session.apply(
            ItemBought(
                "u-scroll",
                "ballista_scroll",
                slot_id="s2",
                paid_price=1800,
                evidence="offer_disappeared_only",
                event_id="e5",
                run_id="run-buy",
                dedup_key="k5",
                frame_id=7,
                source="vision",
            )
        )
        self.assertFalse(res_uncorrob.applied)
        self.assertEqual(res_uncorrob.status, "rejected")
        self.assertEqual(session.state.gold, 1900)
        self.assertEqual(session.state.inventory, ())

        # Corroborated ItemBought succeeds ONCE and clears verify_purchase pending
        res_buy = session.apply(
            ItemBought(
                "u-scroll",
                "ballista_scroll",
                slot_id="s2",
                paid_price=1800,
                evidence="inventory_and_gold",
                expected_gold_after=100,
                event_id="e6",
                run_id="run-buy",
                dedup_key="k6",
                frame_id=8,
                source="vision",
            )
        )
        self.assertTrue(res_buy.applied)
        self.assertEqual(session.state.gold, 100)
        self.assertEqual(len(session.state.inventory), 1)
        self.assertEqual(session.state.pending, ())

        # Duplicate by dedup_key ignored
        res_dup_key = session.apply(
            ItemBought(
                "u-scroll-2",
                "ballista_scroll",
                slot_id="s2",
                paid_price=1800,
                evidence="manual",
                event_id="e7",
                run_id="run-buy",
                dedup_key="k6",
            )
        )
        self.assertFalse(res_dup_key.applied)
        self.assertEqual(res_dup_key.status, "deduped")
        self.assertEqual(session.state.gold, 100)
        self.assertEqual(len(session.state.inventory), 1)

        # Duplicate by same uid (new dedup_key) also ignored
        res_dup_uid = session.apply(
            ItemBought(
                "u-scroll",
                "ballista_scroll",
                slot_id="s2",
                paid_price=1800,
                evidence="manual",
                event_id="e8",
                run_id="run-buy",
                dedup_key="k8",
            )
        )
        self.assertFalse(res_dup_uid.applied)
        self.assertEqual(res_dup_uid.status, "deduped")
        self.assertEqual(session.state.gold, 100)
        self.assertEqual(len(session.state.inventory), 1)


class StaleFrameAndShopRevisionTests(unittest.TestCase):
    def test_stale_ocr_frame_and_shop_revision_dropped(self):
        init = make_initial_state("run-stale", "snap-1", hero="sniper", room=6, phase="shop", scene="shop")
        session = RunSession(init)

        # Newer shelf arrives first (shop_revision=5, frame_id=100)
        new_offer = Offer(5, "s1", "Ballista", 1800, source="vision")
        res_new = session.apply(
            OfferSeen(
                (new_offer,),
                event_id="e1",
                run_id="run-stale",
                dedup_key="k1",
                shop_revision=5,
                frame_id=100,
                source="vision",
            )
        )
        self.assertTrue(res_new.applied)
        self.assertEqual(session.state.shop_revision, 5)
        self.assertEqual(session.state.offers[0].entity_id, "Ballista")

        # Delayed old OCR with older shop_revision=4 (even with newer frame_id=105) MUST be dropped
        old_offer_rev = Offer(4, "s1", "StaleItem", 500, source="vision")
        res_old_rev = session.apply(
            OfferSeen(
                (old_offer_rev,),
                event_id="e2",
                run_id="run-stale",
                dedup_key="k2",
                shop_revision=4,
                frame_id=105,
                source="vision",
            )
        )
        self.assertFalse(res_old_rev.applied)
        self.assertEqual(res_old_rev.status, "stale_dropped")
        self.assertEqual(session.state.offers[0].entity_id, "Ballista")

        # Delayed old OCR with older frame_id=95 MUST be dropped
        res_old_frame = session.apply(
            GoldUpdated(
                10,
                event_id="e3",
                run_id="run-stale",
                dedup_key="k3",
                frame_id=95,
                source="vision",
            )
        )
        self.assertFalse(res_old_frame.applied)
        self.assertEqual(res_old_frame.status, "stale_dropped")
        self.assertIsNone(session.state.gold)

        # Manual override still works regardless of frame_id
        res_manual = session.apply(
            GoldUpdated(1500, event_id="e4", run_id="run-stale", dedup_key="k4", source="manual")
        )
        self.assertTrue(res_manual.applied)
        self.assertEqual(session.state.gold, 1500)


class StashReturnAndEquipTests(unittest.TestCase):
    def test_r8_stash_across_r9_to_r10_requires_return_observation(self):
        init = make_initial_state("run-stash", "snap-1", hero="sniper", room=8, phase="npc", scene="npc")
        session = RunSession(init)
        session.apply(GoldUpdated(1000, event_id="e1", run_id="run-stash", dedup_key="k1"))
        session.apply(
            ItemBought(
                "boots-1",
                "Phase Boots",
                paid_price=300,
                location="main",
                slot=0,
                event_id="e2",
                run_id="run-stash",
                dedup_key="k2",
            )
        )
        session.apply(
            ItemBought(
                "lance-1",
                "Dragon Lance",
                paid_price=400,
                location="main",
                slot=1,
                event_id="e3",
                run_id="run-stash",
                dedup_key="k3",
            )
        )

        # Move Dragon Lance to backpack
        eq = session.apply(
            ItemEquipped("lance-1", "backpack", slot=0, event_id="e4", run_id="run-stash", dedup_key="k4")
        )
        self.assertTrue(eq.applied)
        self.assertEqual([i.uid for i in backpack_inventory(session.state)], ["lance-1"])

        # R8: stash boots until R10
        st = session.apply(
            ItemStashed("boots-1", due_room=10, event_id="e5", run_id="run-stash", dedup_key="k5")
        )
        self.assertTrue(st.applied)
        self.assertEqual([i.uid for i in active_inventory(session.state)], ["lance-1"])
        self.assertEqual([i.uid for i in stashed_inventory(session.state)], ["boots-1"])
        self.assertEqual(session.state.pending, ())

        # Cannot directly equip stashed item before return
        bad_eq = session.apply(
            ItemEquipped("boots-1", "main", slot=0, event_id="e5b", run_id="run-stash", dedup_key="k5b")
        )
        self.assertFalse(bad_eq.applied)

        # R9: still stashed, no due pending yet
        session.apply(RoomChanged(9, "combat", event_id="e6", run_id="run-stash", dedup_key="k6"))
        self.assertEqual(session.state.pending, ())
        self.assertEqual([i.uid for i in active_inventory(session.state)], ["lance-1"])

        # R10: emits verify_stash_return pending check, STILL excluded from active_inventory!
        session.apply(RoomChanged(10, "prep", event_id="e7", run_id="run-stash", dedup_key="k7"))
        self.assertEqual(len(session.state.pending), 1)
        check = session.state.pending[0]
        self.assertEqual(check.kind, "verify_stash_return")
        self.assertEqual(check.target_uid, "boots-1")
        self.assertEqual(check.due_room, 10)
        self.assertEqual([i.uid for i in active_inventory(session.state)], ["lance-1"])

        # ItemReturned restores item to active inventory and resolves pending check
        ret = session.apply(
            ItemReturned("boots-1", location="main", slot=0, event_id="e8", run_id="run-stash", dedup_key="k8")
        )
        self.assertTrue(ret.applied)
        self.assertEqual(session.state.pending, ())
        self.assertEqual({i.uid for i in active_inventory(session.state)}, {"boots-1", "lance-1"})
        self.assertEqual(stashed_inventory(session.state), ())


class UndoRollbackAndReplayTests(unittest.TestCase):
    def test_undo_and_rollback_restore_exact_state(self):
        init = make_initial_state("run-undo", "snap-1", hero="sniper", room=6, phase="shop", scene="shop")
        session = RunSession(init)

        session.apply(GoldUpdated(2000, event_id="e1", run_id="run-undo", dedup_key="k1"))  # rev 1
        snap_rev1 = session.state
        session.apply(LivesUpdated(2, cap=3, life_price=800, event_id="e2", run_id="run-undo", dedup_key="k2"))  # rev 2
        snap_rev2 = session.state
        session.apply(
            ItemBought("u1", "Bracer", paid_price=500, event_id="e3", run_id="run-undo", dedup_key="k3")
        )  # rev 3
        session.apply(CurseApplied("eldritch", target_uid="u1", event_id="e4", run_id="run-undo", dedup_key="k4"))  # rev 4
        session.apply(CurseCleansed("eldritch", target_uid="u1", event_id="e5", run_id="run-undo", dedup_key="k5"))  # rev 5

        # Undo last event -> item has eldritch curse again
        state_rev4 = session.undo()
        self.assertEqual(state_rev4.revision, 4)
        self.assertEqual(state_rev4.inventory[0].negative_effects, ("eldritch",))

        # Rollback to revision 2 -> gold=2000, inventory empty, lives=2
        state_rev2 = session.rollback_to(2)
        self.assertEqual(state_rev2, snap_rev2)

        # Rollback to revision 1
        state_rev1 = session.rollback_to(1)
        self.assertEqual(state_rev1, snap_rev1)

        # Rollback to revision 0 (initial)
        state_rev0 = session.rollback_to(0)
        self.assertEqual(state_rev0, init)

        # Unknown revision raises ValueError
        with self.assertRaises(ValueError):
            session.rollback_to(99)

    def test_deterministic_replay_and_zero_safety_violations(self):
        init = make_initial_state("run-rep", "snap-1", hero="sniper", room=6, phase="shop", scene="shop")
        events = [
            GoldUpdated(1900, event_id="e1", run_id="run-rep", dedup_key="k1", frame_id=10, source="vision"),
            OfferSeen(
                (Offer(2, "s2", "ballista_scroll", 1800, source="vision"),),
                event_id="e2",
                run_id="run-rep",
                dedup_key="k2",
                shop_revision=2,
                frame_id=11,
                source="vision",
            ),
            # Stale OCR frame & stale shop revision
            OfferSeen(
                (Offer(1, "s1", "OldOffer", 100, source="vision"),),
                event_id="e3",
                run_id="run-rep",
                dedup_key="k3",
                shop_revision=1,
                frame_id=12,
                source="vision",
            ),
            # Cross-run event
            GoldUpdated(50, event_id="e4", run_id="other-run", dedup_key="k4", frame_id=13, source="vision"),
            # Disappearance without purchase proof
            OfferDisappeared("s2", "ballista_scroll", event_id="e5", run_id="run-rep", dedup_key="k5", frame_id=14, source="vision"),
            # Confirmed purchase + duplicate repeat
            ItemBought("u1", "ballista_scroll", slot_id="s2", paid_price=1800, evidence="inventory_and_gold", expected_gold_after=100, event_id="e6", run_id="run-rep", dedup_key="k6", frame_id=15, source="vision"),
            ItemBought("u1", "ballista_scroll", slot_id="s2", paid_price=1800, evidence="inventory_and_gold", expected_gold_after=100, event_id="e7", run_id="run-rep", dedup_key="k6", frame_id=16, source="vision"),
            ItemBought("u1", "ballista_scroll", slot_id="s2", paid_price=1800, evidence="manual", event_id="e8", run_id="run-rep", dedup_key="k8"),
        ]
        r1 = replay_events(init, events)
        r2 = replay_events(init, events)
        self.assertEqual(r1.final_state, r2.final_state)
        self.assertEqual(r1.final_state.gold, 100)
        self.assertEqual(len(r1.final_state.inventory), 1)
        self.assertEqual(r1.stale_dropped, 1)
        self.assertEqual(r1.cross_run_dropped, 1)
        self.assertEqual(r1.deduped, 2)
        self.assertEqual(r1.mis_deductions, 0)
        self.assertEqual(r1.duplicate_buys, 0)
        self.assertEqual(r1.cross_run_leaks, 0)


class SQLiteStateStoreTests(unittest.TestCase):
    def test_schema_transactional_commit_dedup_backup_and_replay_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "midway_state.sqlite"
            init = make_initial_state("run-sql", "snap-1", hero="sniper", room=8, phase="shop", scene="shop")
            session = RunSession(init)

            with StateStore(db_path) as store:
                # Verify all 11 §4 v0.7 tables exist
                expected_tables = {
                    "snapshot",
                    "entity",
                    "alias",
                    "recipe",
                    "recipe_part",
                    "run",
                    "event",
                    "instance",
                    "socket",
                    "pending",
                    "advice",
                }
                self.assertTrue(expected_tables.issubset(store.list_tables()))

                store.save_run_initial_state(init)

                e1 = GoldUpdated(2000, event_id="e1", run_id="run-sql", dedup_key="k1")
                session.apply(e1)
                store.append_event_and_sync_state(e1, session.state)

                e2 = ItemBought(
                    "u1",
                    "Dragon Lance",
                    paid_price=1400,
                    socket_capacity=2,
                    augments=("range+100",),
                    event_id="e2",
                    run_id="run-sql",
                    dedup_key="k2",
                )
                session.apply(e2)
                store.append_event_and_sync_state(e2, session.state)

                e3 = ItemStashed("u1", due_room=10, event_id="e3", run_id="run-sql", dedup_key="k3")
                session.apply(e3)
                store.append_event_and_sync_state(e3, session.state)

                e4 = RoomChanged(10, "prep", event_id="e4", run_id="run-sql", dedup_key="k4")
                session.apply(e4)
                store.append_event_and_sync_state(e4, session.state)

                # Verify synced instance, socket, and pending tables
                items = store.load_instances("run-sql")
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0].location, "stash")
                self.assertEqual(items[0].due_room, 10)
                self.assertEqual(items[0].augments, ("range+100",))
                pending = store.load_pending("run-sql")
                self.assertEqual(len(pending), 1)
                self.assertEqual(pending[0].kind, "verify_stash_return")

                # Duplicate (run_id, dedup_key) fails UNIQUE constraint and rolls back cleanly
                dup_ev = GoldUpdated(999, event_id="e-dup", run_id="run-sql", dedup_key="k2")
                with self.assertRaises(sqlite3.IntegrityError):
                    store.append_event_and_sync_state(dup_ev, init)
                # Ensure rollback preserved prior state & rows
                self.assertEqual(len(store.load_run_events("run-sql")), 4)
                self.assertEqual(len(store.load_instances("run-sql")), 1)

                # Simulated mid-transaction failure rolls back event insert atomically
                e5 = ItemReturned("u1", location="main", slot=0, event_id="e5", run_id="run-sql", dedup_key="k5")
                with patch.object(store, "_sync_inventory_and_pending", side_effect=RuntimeError("boom")):
                    with self.assertRaises(RuntimeError):
                        store.append_event_and_sync_state(e5, session.state)
                self.assertEqual(len(store.load_run_events("run-sql")), 4)

                # Backup before migrate creates a valid readable copy
                backup_path = backup_before_migrate(db_path)
                self.assertIsNotNone(backup_path)
                self.assertTrue(backup_path.exists())

                # Verify index on instance(run_id, uid) exists
                idx_rows = store.conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='instance'"
                ).fetchall()
                self.assertIn("idx_instance_run_uid", {r["name"] for r in idx_rows})

                # AdviceShown commits to advice table without altering inventory/gold
                adv = Advice(
                    run_id="run-sql",
                    revision=session.state.revision,
                    shop_revision=session.state.shop_revision,
                    scene="prep",
                    action="核对归还",
                    target_id="u1",
                    cost=None,
                    balance=600,
                    reason="R10 核对寄存归还",
                    expires_ms=123456,
                )
                e_adv = AdviceShown(adv, event_id="e-adv", run_id="run-sql", dedup_key="k-adv")
                session.apply(e_adv)
                store.append_event_and_sync_state(e_adv, session.state)
                adv_count = store.conn.execute(
                    "SELECT COUNT(*) FROM advice WHERE run_id = ?", ("run-sql",)
                ).fetchone()[0]
                self.assertEqual(adv_count, 1)

            # Reopen fresh store & reconstruct exact state via replay_events
            with StateStore(db_path) as reopened:
                replayed = reopened.reconstruct_run("run-sql")
                self.assertEqual(replayed.final_state, session.state)
                self.assertEqual(replayed.mis_deductions, 0)
                self.assertEqual(replayed.duplicate_buys, 0)
                self.assertEqual(replayed.cross_run_leaks, 0)

                # Event round-trip serialization check
                for ev in reopened.load_run_events("run-sql"):
                    self.assertEqual(event_from_dict(event_to_dict(ev)), ev)

    def test_gold_mismatch_rejected_and_all_events_roundtrip(self):
        init = make_initial_state("run-misc", "snap-1", hero="sniper", room=6, phase="shop", scene="shop")
        session = RunSession(init)
        session.apply(GoldUpdated(1000, event_id="e1", run_id="run-misc", dedup_key="k1"))
        bad_buy = session.apply(
            ItemBought(
                "u-bad",
                "Bracer",
                paid_price=500,
                evidence="inventory_and_gold",
                expected_gold_after=999,
                event_id="e2",
                run_id="run-misc",
                dedup_key="k2",
                source="vision",
            )
        )
        self.assertFalse(bad_buy.applied)
        self.assertEqual(bad_buy.status, "rejected")
        self.assertEqual(session.state.gold, 1000)
        self.assertEqual(session.state.inventory, ())

        # Undo after buy clears dedup key so event can be re-applied cleanly
        good_buy = ItemBought(
            "u-ok",
            "Bracer",
            paid_price=500,
            evidence="manual",
            event_id="e3",
            run_id="run-misc",
            dedup_key="k3",
        )
        self.assertTrue(session.apply(good_buy).applied)
        self.assertEqual(session.state.gold, 500)
        session.undo()
        self.assertEqual(session.state.gold, 1000)
        self.assertEqual(session.state.inventory, ())
        self.assertTrue(session.apply(good_buy).applied)
        self.assertEqual(session.state.gold, 500)

        # Verify serialization round-trip for additional event types
        sample_events = [
            HeroHovered("sniper", event_id="s1", run_id="r", dedup_key="d1"),
            HeroLocked("legion-commander", team=("largo",), event_id="s2", run_id="r", dedup_key="d2"),
            LivesUpdated(2, cap=3, life_price=800, event_id="s3", run_id="r", dedup_key="d3"),
            OfferSeen((Offer(1, "s1", "Bracer", 400, already_discounted=True),), refresh_cost=75, event_id="s4", run_id="r", dedup_key="d4"),
            OfferDisappeared("s1", "Bracer", event_id="s5", run_id="r", dedup_key="d5"),
            OfferPinned("s1", True, event_id="s6", run_id="r", dedup_key="d6"),
            ShopRefreshed((Offer(2, "s2", "Ballista", 1800),), paid_cost=75, refresh_cost=100, event_id="s7", run_id="r", dedup_key="d7"),
            ItemEquipped("u1", "backpack", slot=1, event_id="s8", run_id="r", dedup_key="d8"),
            ItemReturned("u1", "main", slot=0, event_id="s9", run_id="r", dedup_key="d9"),
            CurseApplied("clockwerk", event_id="s10", run_id="r", dedup_key="d10"),
            CurseCleansed("clockwerk", event_id="s11", run_id="r", dedup_key="d11"),
            FrogUsed(event_id="s12", run_id="r", dedup_key="d12"),
            ManualOverride({"route": "hidden", "has_book": True}, event_id="s13", run_id="r", dedup_key="d13"),
            RunRestarted("r2", keep_config=False, event_id="s14", run_id="r", dedup_key="d14"),
        ]
        for ev in sample_events:
            self.assertEqual(event_from_dict(event_to_dict(ev)), ev)


if __name__ == "__main__":
    unittest.main()
