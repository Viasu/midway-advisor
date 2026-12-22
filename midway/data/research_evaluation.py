"""Offline, whole-match holdout for comparing three recommendation strategies."""
import argparse
import json
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from .research import _check_selected


STRATEGIES = ("rules", "rules_sites", "rules_sites_history")


def _date(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def split_report(report, cutoff):
    """A match is entirely training, entirely test, or excluded at the boundary."""
    boundary = _date(cutoff)
    groups = defaultdict(list)
    outcomes = defaultdict(set)
    record_ids = set()
    for group in report["matched"]:
        match_id = str(group["match_id"])
        for record in group["records"]:
            if record["record_id"] in record_ids:
                raise ValueError("核对报告包含重复记录 ID")
            record_ids.add(record["record_id"])
            groups[match_id].append(record)
        outcomes[match_id].add(group["won"])
    partitions = {"train": [], "test": [], "boundary_excluded": []}
    for match_id, rows in sorted(groups.items()):
        dates = [_date(row["recorded_at"]) for row in rows]
        partition = "train" if max(dates) < boundary else "test" if min(dates) >= boundary else "boundary_excluded"
        if len(outcomes[match_id]) != 1 or type(next(iter(outcomes[match_id]))) is not bool:
            raise ValueError("同场比赛的核对结果冲突")
        partitions[partition].append(dict(match_id=match_id, won=next(iter(outcomes[match_id])), records=rows))
    return partitions


def compare_predictions(report, cutoff, predictions):
    """Compare externally generated held-out predictions to recorded action choices.

    This scores agreement and abstention, not causal gain. Strategy predictions
    must be built using only the returned training partition. Outcome is counted
    once per match for each strategy's agreement cohort.
    """
    partitions = split_report(report, cutoff)
    if not isinstance(predictions, Mapping) or any(not isinstance(value, Mapping) for value in predictions.values()):
        raise ValueError("各策略预测必须为按记录 ID 索引的对象")
    results = {}
    for strategy in STRATEGIES:
        version = predictions.get(strategy, {})
        counts = dict(eligible_actions=0, predictions=0, agreed_actions=0,
                      invalid_predictions=0, agreed_matches=0, agreed_match_wins=0)
        for match in partitions["test"]:
            agreed = False
            for record in match["records"]:
                counts["eligible_actions"] += 1
                predicted = version.get(record["record_id"])
                if predicted is None:
                    continue
                try:
                    selected = _check_selected(predicted["action"], predicted.get("slot_ids", []),
                                               record["pre_action"]["offers"])
                except (KeyError, TypeError, ValueError):
                    counts["invalid_predictions"] += 1
                    continue
                counts["predictions"] += 1
                actual = record["selected"]
                if selected["action"] == actual["action"] and sorted(selected["slot_ids"]) == sorted(actual["slot_ids"]):
                    counts["agreed_actions"] += 1
                    agreed = True
            if agreed:
                counts["agreed_matches"] += 1
                if match["won"]:
                    counts["agreed_match_wins"] += 1
        counts["coverage"] = counts["predictions"] / counts["eligible_actions"] if counts["eligible_actions"] else None
        counts["agreement"] = counts["agreed_actions"] / counts["predictions"] if counts["predictions"] else None
        results[strategy] = counts
    return dict(cutoff=cutoff, partitions={key: [row["match_id"] for row in rows] for key, rows in partitions.items()},
                strategies=results)


def main(argv=None):
    parser = argparse.ArgumentParser(description="按整局和日期隔离并比较离线推荐")
    parser.add_argument("--verified", type=Path, required=True)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--generate", action="store_true", help="从行动前状态生成三组策略预测")
    parser.add_argument("--snapshots", nargs="*", type=Path, default=[], help="行动当时的离线统计快照 JSON")
    parser.add_argument("--recipe-profile", type=Path, help="与行动前记录相同的配方档案 JSON")
    args = parser.parse_args(argv)
    report = json.loads(args.verified.read_text(encoding="utf8"))
    if args.generate and args.predictions is not None:
        parser.error("--generate 与 --predictions 互斥")
    if args.recipe_profile is not None and not args.generate:
        parser.error("--recipe-profile 需配合 --generate")
    if args.generate:
        from .research_predictions import generate_predictions
        from ..engine.recipes import load_recipe_profile
        snapshots = [json.loads(path.read_text(encoding="utf8")) for path in args.snapshots]
        graph = load_recipe_profile(args.recipe_profile) if args.recipe_profile else None
        predictions = generate_predictions(report, args.cutoff, snapshots, recipe_graph=graph)
        result = dict(predictions=predictions, evaluation=compare_predictions(report, args.cutoff, predictions))
    elif args.predictions is None:
        result = split_report(report, args.cutoff)
    else:
        result = compare_predictions(report, args.cutoff, json.loads(args.predictions.read_text(encoding="utf8")))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
