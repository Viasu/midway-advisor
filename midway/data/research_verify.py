"""Verify local journal records against explicitly supplied match metadata."""
import argparse
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path

from .research import ResearchJournal


def verify_journal(records, confirmations, *, matches, hero_ids):
    """Report research-only matches and rejection reasons without modifying the journal.

    Match, slot, patch and hero identifiers must match the supplied metadata.
    Confirmations are keyed by local run ID and attest to mode, player, patch,
    and the action-before state. Match metadata cannot verify the shop itself.
    """
    if not all(isinstance(value, Mapping) for value in (confirmations, matches, hero_ids)):
        raise ValueError("核对表、比赛元数据和英雄映射必须为对象")
    rejected = []
    groups = {}
    for row in records:
        state = row["pre_action"]
        run_id, match_id = state["run_id"], row.get("match_id")
        confirmation = confirmations.get(run_id, {})
        raw = matches.get(match_id)
        reason = None
        if not match_id:
            reason = "未关联比赛 ID"
        elif not isinstance(confirmation, Mapping) or any(confirmation.get(key) is not True for key in
                ("verified_mode", "verified_player", "verified_patch", "verified_before")):
            reason = "缺少模式、玩家、补丁或行动前状态的人工核对"
        elif row.get("candidates_complete") is not True or state.get("gold") is None or any(
                offer.get("price") is None for offer in state["offers"]):
            reason = "行动前货架、实价或余额不完整"
        elif type(confirmation.get("slot")) is not int or confirmation["slot"] not in range(4):
            reason = "玩家槽位无效"
        elif type(hero_ids.get(state["hero"])) is not int or hero_ids[state["hero"]] <= 0:
            reason = "缺少已核实的英雄 ID 映射"
        elif not isinstance(raw, Mapping) or str(raw.get("match_id")) != match_id:
            reason = "缺少匹配的比赛元数据"
        elif (raw.get("game_mode"), raw.get("lobby_type"), raw.get("human_players")) != (19, 12, 4):
            reason = "比赛模式筛选未通过"
        elif confirmation.get("patch") is None or raw.get("patch") != confirmation["patch"]:
            reason = "比赛补丁无法核实"
        else:
            players = raw.get("players")
            if not isinstance(players, list) or sum(isinstance(player, Mapping)
                    and type(player.get("player_slot")) is int and type(player.get("hero_id")) is int
                    and player.get("player_slot") == confirmation["slot"]
                    and player.get("hero_id") == hero_ids[state["hero"]] for player in players) != 1:
                reason = "玩家槽位和英雄无法核实"
            elif type(raw.get("radiant_win")) is not bool or (
                    row.get("won") is not None and row["won"] != raw["radiant_win"]):
                reason = "比赛结果缺失或与手动结果冲突"
        if reason:
            rejected.append(dict(record_id=row["record_id"], match_id=match_id, reason=reason))
            continue
        groups.setdefault((match_id, confirmation["slot"]), []).append(row)

    matched = []
    for (match_id, slot), rows in groups.items():
        if len({row["pre_action"]["run_id"] for row in rows}) > 1:
            rejected.extend(dict(record_id=row["record_id"], match_id=match_id,
                                 reason="同一比赛槽位关联了不同本地对局") for row in rows)
            continue
        matched.append(dict(match_id=match_id, slot=slot, patch=matches[match_id]["patch"],
                            won=matches[match_id]["radiant_win"], records=rows))
    return dict(matched=matched, rejected=rejected,
                matched_matches=len({row["match_id"] for row in matched}),
                matched_actions=sum(len(row["records"]) for row in matched),
                excluded_by_reason=dict(Counter(row["reason"] for row in rejected)))


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线核对本地研究记录")
    for name in ("journal", "confirmations", "matches", "hero-ids"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    args = parser.parse_args(argv)
    load = lambda path: json.loads(path.read_text(encoding="utf8"))
    result = verify_journal(ResearchJournal(args.journal).read(), load(args.confirmations),
                            matches=load(args.matches), hero_ids=load(args.hero_ids))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
