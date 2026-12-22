from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from midway.domain import RunState
from midway.state.events import AdviceShown, ItemBought, OfferDisappeared, RunEvent, RunRestarted
from midway.state.reducer import ApplyResult, RunReducer, RunSession


@dataclass(frozen=True)
class ReplayResult:
    initial_state: RunState
    final_state: RunState
    records: tuple[ApplyResult, ...]
    applied_events: tuple[RunEvent, ...]
    applied_count: int
    deduped: int
    stale_dropped: int
    cross_run_dropped: int
    rejected: int
    mis_deductions: int
    duplicate_buys: int
    cross_run_leaks: int


def replay_events(
    initial_state: RunState,
    events: Sequence[RunEvent],
    *,
    config: dict[str, Any] | None = None,
    reducer: RunReducer | None = None,
) -> ReplayResult:
    """Deterministically replay events and audit state-machine safety invariants."""
    session = RunSession(initial_state, config=config, reducer=reducer)

    applied_count = 0
    deduped = 0
    stale_dropped = 0
    cross_run_dropped = 0
    rejected = 0
    mis_deductions = 0
    duplicate_buys = 0
    cross_run_leaks = 0

    for event in events:
        before = session.state
        before_uids = {item.uid for item in before.inventory}
        res = session.apply(event)
        after = res.state

        if res.status == "applied":
            applied_count += 1
        elif res.status == "deduped":
            deduped += 1
        elif res.status == "stale_dropped":
            stale_dropped += 1
        elif res.status == "cross_run_dropped":
            cross_run_dropped += 1
        else:
            rejected += 1

        # Audit 1: Cross-run leaks
        if event.run_id != before.run_id and after != before:
            cross_run_leaks += 1
        if isinstance(event, RunRestarted) and res.applied:
            if (
                after.gold is not None
                or after.inventory
                or after.offers
                or after.effects
                or after.pending
                or after.route is not None
                or after.has_book
                or after.frog_used
            ):
                cross_run_leaks += 1

        # Audit 2: Mis-deductions
        if isinstance(event, (OfferDisappeared, AdviceShown)):
            if after.gold != before.gold or after.inventory != before.inventory:
                mis_deductions += 1
        if not res.applied:
            if after.gold != before.gold or after.inventory != before.inventory:
                mis_deductions += 1
        if after.gold is not None and after.gold < 0:
            mis_deductions += 1

        # Audit 3: Duplicate buys
        after_uids = [item.uid for item in after.inventory]
        if len(set(after_uids)) != len(after_uids):
            duplicate_buys += 1
        if (
            isinstance(event, ItemBought)
            and event.uid in before_uids
            and (after.gold != before.gold or len(after.inventory) != len(before.inventory))
        ):
            duplicate_buys += 1

    return ReplayResult(
        initial_state=initial_state,
        final_state=session.state,
        records=tuple(session.audit_log),
        applied_events=tuple(session.events),
        applied_count=applied_count,
        deduped=deduped,
        stale_dropped=stale_dropped,
        cross_run_dropped=cross_run_dropped,
        rejected=rejected,
        mis_deductions=mis_deductions,
        duplicate_buys=duplicate_buys,
        cross_run_leaks=cross_run_leaks,
    )
