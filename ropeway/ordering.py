"""Requirement 3: out-of-order event reconciliation and microbatch assignment.

Rule (implemented here and independently re-implemented in
:mod:`ropeway.reference`):

1. Merge online events and cached backfill fragment members.
2. Sort by ``(event_ts ascending, arrival_seq ascending, canonical_index)``.
   Event time is the primary order; arrival order breaks ties.
3. Cut the sorted sequence into microbatches of ``microbatch_size``.
4. Group ``accumulation_steps * dp_size`` microbatches per optimizer step;
   within a step each DP replica receives a contiguous block of
   ``accumulation_steps`` microbatches:
       step   = mb_index // (K * D)
       q      = mb_index %  (K * D)
       dp     = q // K
       slot   = q % K

Every sample gets exactly one immutable ``(step, dp, slot, mb)`` binding;
backfill fragments that straddle a step boundary therefore never cause a
sample to be consumed in two steps.
"""

from __future__ import annotations

import math
from typing import Any


def reorder_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return events sorted by event time then arrival order."""
    return sorted(
        events,
        key=lambda e: (
            int(e["event_ts"]),
            int(e.get("arrival_seq", 0)),
            int(e.get("canonical_index", 0)),
            e["event_id"],
        ),
    )


def build_microbatch_plan(
    events: list[dict[str, Any]],
    config: dict[str, Any],
    mapping: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the canonical reordered microbatch plan and per-sample records."""
    microbatch_size = int(config["microbatch_size"])
    dp_size = int(config["dp_size"])
    accum = int(config["accumulation_steps"])

    ordered = reorder_events(events)
    total = len(ordered)
    mb_count = math.ceil(total / microbatch_size) if total else 0
    window = accum * dp_size

    param_shards_by_dp: dict[int, list[str]] = {}
    if mapping is not None:
        for dp in range(dp_size):
            param_shards_by_dp[dp] = sorted(
                s["shard_id"] for s in mapping["shards"] if s["dp_rank"] == dp
            )

    microbatches: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []

    for mb_index in range(mb_count):
        chunk = ordered[mb_index * microbatch_size:(mb_index + 1) * microbatch_size]
        step_index = mb_index // window
        q = mb_index % window
        dp_rank = q // accum
        slot = q % accum
        mb = {
            "mb_index": mb_index,
            "step_index": step_index,
            "dp_rank": dp_rank,
            "slot_in_accum": slot,
            "window_position": q,
            "start_reordered_index": mb_index * microbatch_size,
            "end_reordered_index": min(total, (mb_index + 1) * microbatch_size),
            "size": len(chunk),
            "sample_event_ids": [e["event_id"] for e in chunk],
            "canonical_indices": [int(e.get("canonical_index", -1)) for e in chunk],
        }
        microbatches.append(mb)

        for offset_in_mb, event in enumerate(chunk):
            records.append({
                "event_id": event["event_id"],
                "reordered_index": mb_index * microbatch_size + offset_in_mb,
                "source_canonical_index": int(event.get("canonical_index", -1)),
                "terminal_id": event["terminal_id"],
                "event_type": event["event_type"],
                "label": int(event["label"]),
                "event_ts": int(event["event_ts"]),
                "event_time": event["event_time"],
                "arrival_seq": int(event.get("arrival_seq", 0)),
                "arrival_ts": event.get("arrival_ts"),
                "report_channel": event["report_channel"],
                "fragment_id": event.get("fragment_id"),
                "mb_index": mb_index,
                "mb_offset": offset_in_mb,
                "microbatch_size": microbatch_size,
                "step_index": step_index,
                "optimizer_step": step_index,
                "dp_rank": dp_rank,
                "slot_in_accum": slot,
                "data_shard_id": f"dp-replica-{dp_rank}",
                "assigned_param_shards": param_shards_by_dp.get(dp_rank, []),
                "consume_binding": "canonical-once",
            })

    # dp_sample_offset = position inside the concatenated sample stream of the
    # DP replica (its assigned microbatches in canonical mb order).
    dp_cursor: dict[int, int] = {d: 0 for d in range(dp_size)}
    mb_by_index = {mb["mb_index"]: mb for mb in microbatches}
    records_by_mb: dict[int, list[dict[str, Any]]] = {}
    for rec in records:
        records_by_mb.setdefault(rec["mb_index"], []).append(rec)
    for mb in microbatches:
        dp = mb["dp_rank"]
        base = dp_cursor[dp]
        for offset, rec in enumerate(records_by_mb[mb["mb_index"]]):
            rec["dp_sample_offset"] = base + offset
        dp_cursor[dp] += mb["size"]

    dp_microbatches: dict[str, list[int]] = {
        str(d): [mb["mb_index"] for mb in microbatches if mb["dp_rank"] == d]
        for d in range(dp_size)
    }
    dp_sample_counts = {str(d): dp_cursor[d] for d in range(dp_size)}

    step_count = (mb_count + window - 1) // window if mb_count else 0
    return {
        "schema": "ropeway.microbatch_plan.v1",
        "seed": config.get("seed"),
        "microbatch_size": microbatch_size,
        "dp_size": dp_size,
        "accumulation_steps": accum,
        "window_microbatches": window,
        "event_count": total,
        "microbatch_count": mb_count,
        "step_count": step_count,
        "rule": "sort(event_ts, arrival_seq); mb=ceil(N/M); step=mb//(K*D); "
                "dp=(mb%(K*D))//K; slot=(mb%(K*D))%K",
        "microbatches": microbatches,
        "per_sample_records": records,
        "dp_microbatch_indices": dp_microbatches,
        "dp_sample_counts": dp_sample_counts,
    }


def iter_dispatch(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Lockstep dispatch order: step -> accumulation slot -> DP replica."""
    return sorted(
        plan["microbatches"],
        key=lambda mb: (mb["step_index"], mb["slot_in_accum"], mb["dp_rank"]),
    )


def closure_microbatches(
    plan: dict[str, Any],
    step_index: int,
    completed_slots: int,
    dp_rank: int | None = None,
) -> list[dict[str, Any]]:
    """Microbatches already processed inside an open step before preemption."""
    return [
        mb for mb in plan["microbatches"]
        if mb["step_index"] == step_index
        and mb["slot_in_accum"] < completed_slots
        and (dp_rank is None or mb["dp_rank"] == dp_rank)
    ]


def fragment_step_span(plan: dict[str, Any], fragment_id: str) -> dict[str, Any]:
    """Summarize which optimizer steps a backfill fragment's samples bind to."""
    records = [r for r in plan["per_sample_records"] if r["fragment_id"] == fragment_id]
    steps = sorted({r["step_index"] for r in records})
    mb_indices = sorted({r["mb_index"] for r in records})
    dp_ranks = sorted({r["dp_rank"] for r in records})
    return {
        "fragment_id": fragment_id,
        "sample_count": len(records),
        "step_indices": steps,
        "crosses_step_boundary": len(steps) > 1,
        "mb_indices": mb_indices,
        "dp_ranks": dp_ranks,
        "event_ids": [r["event_id"] for r in records],
    }


def shard_consumption_intervals(
    plan: dict[str, Any], mapping: dict[str, Any]
) -> dict[str, Any]:
    """Full assigned consumption interval for every parameter shard.

    All TP slices of one DP replica process the same microbatch stream, so the
    interval is keyed by the parameter shard but derived from its DP rank.
    """
    intervals: dict[str, Any] = {}
    for shard in mapping["shards"]:
        dp = shard["dp_rank"]
        mb_indices = plan["dp_microbatch_indices"][str(dp)]
        sample_count = int(plan["dp_sample_counts"][str(dp)])
        intervals[shard["shard_id"]] = {
            "shard_id": shard["shard_id"],
            "param_name": shard["param_name"],
            "tp_rank": shard["tp_rank"],
            "dp_rank": dp,
            "owner_node": shard["owner_node"],
            "assigned_mb_indices": mb_indices,
            "assigned_sample_count": sample_count,
            "interval_start_sample_offset": 0,
            "interval_end_sample_offset": sample_count,
            "interval": f"[0,{sample_count})",
        }
    return intervals
