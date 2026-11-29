"""策略参数或事件流变化后的增量重算，并与全量重算逐作业比对。"""
from __future__ import annotations

from .loader import affected_start_tick, apply_change, compute_tick_cap, group_events
from .scheduler import SimState, job_outcomes, restore_state, simulate


def run_baseline(jobs, nodes, volumes, events):
    """原始事件流的全量运行，保留逐时刻快照供增量重算回滚。"""
    cap = compute_tick_cap(jobs, events)
    state = SimState(jobs, nodes, volumes)
    snapshots = {}
    tick_logs = simulate(state, group_events(events), 0, cap, snapshots)
    return state, tick_logs, snapshots, cap


def recompute_with_change(jobs, nodes, volumes, events, change, snapshots):
    """对变化分别做全量重算与增量重算，返回比对结论。

    增量重算：把状态回滚到受影响起始时刻的快照，仅重放受影响区间；
    全量重算：从零时刻重放整个变化后事件流。
    """
    new_jobs, new_events = apply_change(jobs, events, change)
    affected = affected_start_tick(jobs, change)
    cap = compute_tick_cap(new_jobs, new_events)
    events_by_tick = group_events(new_events)

    full_state = SimState(new_jobs, nodes, volumes)
    full_logs = simulate(full_state, events_by_tick, 0, cap)
    full_outcomes = job_outcomes(full_state)

    template = SimState(jobs, nodes, volumes)
    if affected in snapshots:
        inc_state = restore_state(template, new_jobs, snapshots[affected])
        start = affected
    else:
        inc_state = SimState(new_jobs, nodes, volumes)
        start = 0
    inc_logs = simulate(inc_state, events_by_tick, start, cap)
    inc_outcomes = job_outcomes(inc_state)

    mismatch = None
    for job_id in sorted(full_outcomes):
        if full_outcomes[job_id] != inc_outcomes[job_id]:
            mismatch = {
                "job_id": job_id,
                "full": full_outcomes[job_id],
                "incremental": inc_outcomes[job_id],
            }
            break
    return {
        "affected_start_tick": affected,
        "incremental_replayed_ticks": [
            start,
            max(inc_logs) if inc_logs else start,
        ],
        "full_recompute_ticks": max(full_logs) if full_logs else 0,
        "consistent": mismatch is None,
        "first_mismatch": mismatch,
        "conclusion": (
            "增量重算与全量重算逐作业一致"
            if mismatch is None
            else f"首个不一致作业: {mismatch['job_id']}"
        ),
    }
