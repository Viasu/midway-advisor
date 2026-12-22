"""Replay manually transcribed, partial observations from real shop screenshots."""

import argparse
import json
from pathlib import Path

from midway.engine.recipes import ShopUnit, load_recipe_profile
from midway.service import Run


ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "tests" / "replays" / "real_shop_void_spirit.json"


def replay_frame(snapshot, fixture, frame, profile):
    offers = [dict(slot_id=slot, entity_id=item, price=price, already_discounted=True)
              for slot, item, _, price in frame["offers"]]
    run = Run(snapshot)
    if profile is not None:
        run.recipe_graph = profile
    result = run.submit(dict(revision=1, hero=fixture["hero"], difficulty=fixture["difficulty"],
                             room=frame["room"], gold=frame["gold"], free_slots=frame["free_slots"],
                             stage="shop", shop_complete=False, refresh_cost=0,
                             owned=frame.get("known_inventory", []), offers=offers))
    state = run.confirmed_state
    budget = result["budget"]
    primary = budget["primary"] if budget else None
    price_by_slot = {offer["slot_id"]: offer["price"] for offer in offers}
    gold_check = None
    if primary:
        spend_steps = [step for step in primary["steps"] if step["kind"] in ("buy", "craft")]
        if spend_steps:
            spent = 0
            gold_check = True
            for step in spend_steps:
                slot_id = step["slot_id"]
                slots = slot_id.split(",") if slot_id else []
                if not slots or any(slot not in price_by_slot for slot in slots):
                    gold_check = False
                    break
                expected = sum(price_by_slot[slot] for slot in slots)
                spent += expected
                gold_check &= (step["cost"] == expected
                               and step["balance_after"] == state.gold - spent
                               and spent <= state.gold)

    craft = None
    if evidence := frame.get("craft_evidence"):
        target = evidence["target"]
        graph = run.recipe_graph
        craft = dict(evidence, route_available=bool(graph.routes_for(target)),
                     offered_gold=price_by_slot[evidence["slot"]])
        if craft["route_available"]:
            shelf = [ShopUnit(offer["slot_id"], offer["entity_id"], offer["price"], True)
                     for offer in offers]
            evaluation = graph.evaluate_target(target, state.inventory, shelf)

            def matches_craft(step):
                return (step["kind"] == "craft" and step["target_id"] == evaluation.target_id
                        and step["slot_id"] == evidence["slot"])

            plans = [primary, *budget["alternatives"]] if budget else []
            craft.update(craftable_now=evaluation.craftable_now and evaluation.known_gold_cost <= state.gold,
                         evaluated_gold=evaluation.known_gold_cost,
                         evaluated_balance=state.gold - evaluation.known_gold_cost,
                         primary_starts_with_craft=bool(primary and primary["steps"]
                                                        and matches_craft(primary["steps"][0])),
                         craft_present_in_budget=any(matches_craft(step)
                                                     for plan in plans for step in plan["steps"]))
    return dict(image=frame["image"], stage_label=frame["stage_label"], room=frame["room"],
                phase=state.phase, gold=state.gold, free_slots=frame["free_slots"],
                recipe_catalog_id=result["recipe_catalog_id"], primary=primary,
                displayed_action=result["advice"]["action"], primary_gold_check=gold_check,
                craft=craft)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, help="回放时使用的配方证据文件")
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_text(encoding="utf8"))
    snapshot = json.loads((ROOT / "seed.json").read_text(encoding="utf8"))
    profile = load_recipe_profile(args.profile) if args.profile else None
    rows = [replay_frame(snapshot, fixture, frame, profile) for frame in fixture["frames"]]
    print(json.dumps(dict(frames=len(rows),
                          shop_phase_frames=sum(row["phase"] == "shop" for row in rows),
                          checked_primary_spend_frames=sum(row["primary_gold_check"] is not None for row in rows),
                          passed_primary_spend_frames=sum(row["primary_gold_check"] is True for row in rows),
                          research_eligible_matches=0, research_eligible_actions=0,
                          results=rows), ensure_ascii=True, indent=2))
    return int(any(row["primary_gold_check"] is False for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
