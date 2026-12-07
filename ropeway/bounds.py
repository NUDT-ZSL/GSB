"""Requirement 4: safe resume lower bound at a mid-accumulation stop."""

from __future__ import annotations

from typing import Any


def _dp_sample_offset_at_step_start(plan: dict[str, Any], step_index: int, dp: int) -> int:
    """Samples of DP ``dp`` carried by microbatches in steps before ``step``."""
    total = 0
    for mb in plan["microbatches"]:
        if mb["dp_rank"] == dp and mb["step_index"] < step_index:
            total += mb["size"]
    return total


def _consumed_sample_count_at(plan: dict[str, Any], step_index: int,
                               completed_slots: int, dp: int) -> int:
    total = 0
    for mb in plan["microbatches"]:
        if mb["dp_rank"] != dp:
            continue
        if mb["step_index"] < step_index:
            total += mb["size"]
        elif mb["step_index"] == step_index and mb["slot_in_accum"] < completed_slots:
            total += mb["size"]
    return total


def derive_safe_lower_bound(
    plan: dict[str, Any],
    mapping: dict[str, Any],
    interrupt: dict[str, Any],
) -> dict[str, Any]:
    """Derive the conservative safe resume boundary.

    The last committed optimizer step is ``step_index - 1``; the open step
    ``step_index`` has ``completed_slots`` of K accumulation slots finished
    per DP replica. Because gradient accumulators are not checkpointed, the
    safe lower bound reopens the open step at slot 0 and replays the already
    processed slots as the recompute closure.
    """
    g = int(interrupt["step_index"])
    c = int(interrupt["completed_slots"])
    k = int(plan["accumulation_steps"])
    d_count = int(plan["dp_size"])
    window = int(plan["window_microbatches"])

    per_dp: dict[str, Any] = {}
    for dp in range(d_count):
        first_open_mb = g * window + dp * k
        replay_mbs = [
            mb["mb_index"] for mb in plan["microbatches"]
            if mb["step_index"] == g and mb["dp_rank"] == dp
            and mb["slot_in_accum"] < c
        ]
        lb_offset = _dp_sample_offset_at_step_start(plan, g, dp)
        consumed_at_stop = _consumed_sample_count_at(plan, g, c, dp)
        replay_samples = sum(
            mb["size"] for mb in plan["microbatches"] if mb["mb_index"] in set(replay_mbs)
        )
        next_slot = c
        next_mb = g * window + dp * k + next_slot if next_slot < k else None
        per_dp[str(dp)] = {
            "dp_rank": dp,
            "completed_slots_in_open": c,
            "accumulation_steps": k,
            "open_step_first_mb_index": first_open_mb,
            "recompute_closure_mb_indices": replay_mbs,
            "recompute_closure_sample_count": replay_samples,
            "safe_microbatch_lb_mb_index": first_open_mb,
            "resume_slot_after_recompute": next_slot,
            "resume_next_mb_index": next_mb,
            "shard_sample_offset_lb": lb_offset,
            "consumed_sample_count_at_interrupt": consumed_at_stop,
            "next_unconsumed_sample_offset": consumed_at_stop,
        }

    shard_bounds: list[dict[str, Any]] = []
    for shard in mapping["shards"]:
        dp = shard["dp_rank"]
        dp_info = per_dp[str(dp)]
        shard_bounds.append({
            "shard_id": shard["shard_id"],
            "owner_node": shard["owner_node"],
            "dp_rank": dp,
            "param_name": shard["param_name"],
            "tp_rank": shard["tp_rank"],
            "committed_step_index": g - 1,
            "committed_optimizer_step_count": g,
            "open_step_index": g,
            "completed_microbatches_in_open": c,
            "completed_microbatches_total_for_dp": sum(
                1 for mb in plan["microbatches"]
                if mb["dp_rank"] == dp and (
                    mb["step_index"] < g or
                    (mb["step_index"] == g and mb["slot_in_accum"] < c))
            ),
            "global_step_lower_bound": g,
            "microbatch_lb_mb_index": dp_info["safe_microbatch_lb_mb_index"],
            "shard_sample_offset_lb": dp_info["shard_sample_offset_lb"],
            "recompute_closure_mb_indices": dp_info["recompute_closure_mb_indices"],
        })

    bound = {
        "schema": "ropeway.safe_lower_bound.v1",
        "interrupt": {"preempt_id": interrupt.get("preempt_id"),
                      "step_index": g, "completed_slots": c,
                      "target_node_id": interrupt.get("target_node_id")},
        "rule": "Resume at open step g; committed step g-1 is immutable. "
                "Replay slots [0,c) to rebuild lost gradient accumulators, then "
                "continue at slot c. The bound offset is the first sample of "
                "the open step and never advances past consumed samples.",
        "last_committed_step_index": g - 1,
        "committed_step_count": g,
        "global_step_lower_bound": g,
        "open_step_index": g,
        "microbatch_lower_bound": {
            "rule": "first microbatch index of the open step window",
            "window_microbatches": window,
            "per_dp": per_dp,
        },
        "shard_bounds": shard_bounds,
    }
    bound["invariants"] = check_bound_invariants(plan, mapping, bound)
    return bound


def check_bound_invariants(plan: dict[str, Any], mapping: dict[str, Any],
                          bound: dict[str, Any]) -> list[dict[str, Any]]:
    """Assert the bound neither rolls back commits nor skips unconsumed data."""
    issues: list[dict[str, Any]] = []
    g = bound["global_step_lower_bound"]
    if g <= bound["last_committed_step_index"]:
        issues.append({"code": "E_BOUND_ROLLBACK_COMMITTED_STEP",
                       "detail": f"global LB {g} must be > last committed "
                                 f"{bound['last_committed_step_index']}"})
    for shard_bound in bound["shard_bounds"]:
        dp_info = bound["microbatch_lower_bound"]["per_dp"][str(shard_bound["dp_rank"])]
        if shard_bound["shard_sample_offset_lb"] > dp_info["consumed_sample_count_at_interrupt"]:
            issues.append({
                "code": "E_BOUND_PASSED_UNCONSUMED_SAMPLE",
                "shard_id": shard_bound["shard_id"],
                "detail": "LB offset lies beyond the consumed frontier",
            })
        if shard_bound["global_step_lower_bound"] != g:
            issues.append({
                "code": "E_BOUND_INCONSISTENT_GLOBAL_STEP",
                "shard_id": shard_bound["shard_id"],
            })
    # Every recompute closure mb must be a real processed prefix of the open
    # step and must not include the not-yet-consumed resume cursor.
    c = int(bound["interrupt"]["completed_slots"])
    for dp_key, info in bound["microbatch_lower_bound"]["per_dp"].items():
        closure_slots = sorted(
            mb["slot_in_accum"] for mb in plan["microbatches"]
            if mb["mb_index"] in set(info["recompute_closure_mb_indices"])
        )
        if closure_slots != list(range(c)):
            issues.append({
                "code": "E_BOUND_CLOSURE_NOT_PREFIX",
                "dp_rank": int(dp_key),
                "closure_slots": closure_slots, "expected": list(range(c)),
            })
    return issues
