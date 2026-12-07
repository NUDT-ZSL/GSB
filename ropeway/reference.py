"""Requirement 7: independent reference position calculator.

This module deliberately re-implements the reorder/partition rules from the
spec without importing :mod:`ropeway.ordering`, so the kernel output is
checked against a second code path. It also recomputes per-shard consumption
intervals and the safe lower-bound coordinates, then performs a per-sample
field-by-field comparison with attribution of the first divergence.
"""

from __future__ import annotations

from typing import Any


def reference_reorder(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Independent implementation of the event-time/arrival-order sort."""
    return sorted(
        [dict(e) for e in events],
        key=lambda e: (e["event_ts"], e.get("arrival_seq", 0),
                       e.get("canonical_index", 0), e["event_id"]),
    )


def reference_records(events: list[dict[str, Any]], config: dict[str, Any],
                      mapping: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Compute the canonical per-sample consumption records from scratch."""
    m = int(config["microbatch_size"])
    d_count = int(config["dp_size"])
    k = int(config["accumulation_steps"])
    window = k * d_count
    ordered = reference_reorder(events)

    dp_shards: dict[int, list[str]] = {}
    if mapping is not None:
        for d in range(d_count):
            dp_shards[d] = [s["shard_id"] for s in mapping["shards"] if s["dp_rank"] == d]

    # First pass: assign mb/step/dp/slot.
    raw: list[dict[str, Any]] = []
    for position, event in enumerate(ordered):
        mb_index = position // m
        offset = position % m
        step = mb_index // window
        q = mb_index % window
        dp = q // k
        slot = q % k
        raw.append({
            "event_id": event["event_id"],
            "reordered_index": position,
            "source_canonical_index": event.get("canonical_index", -1),
            "mb_index": mb_index,
            "mb_offset": offset,
            "step_index": step,
            "optimizer_step": step,
            "dp_rank": dp,
            "slot_in_accum": slot,
            "fragment_id": event.get("fragment_id"),
            "arrival_seq": event.get("arrival_seq", 0),
            "event_ts": event["event_ts"],
            "data_shard_id": f"dp-replica-{dp}",
            "assigned_param_shards": sorted(dp_shards.get(dp, [])),
        })

    # Second pass: dp-local sample offset in the concatenated DP stream.
    dp_seen: dict[int, int] = {d: 0 for d in range(d_count)}
    mb_sizes: dict[int, int] = {}
    for rec in raw:
        mb_sizes[rec["mb_index"]] = mb_sizes.get(rec["mb_index"], 0) + 1
    mb_dp: dict[int, int] = {rec["mb_index"]: rec["dp_rank"] for rec in raw}
    mb_base: dict[int, int] = {}
    for mb_index in sorted(mb_sizes):
        dp = mb_dp[mb_index]
        mb_base[mb_index] = dp_seen[dp]
        dp_seen[dp] += mb_sizes[mb_index]
    for rec in raw:
        rec["dp_sample_offset"] = mb_base[rec["mb_index"]] + rec["mb_offset"]
    return raw


def reference_shard_intervals(records: list[dict[str, Any]],
                             mapping: dict[str, Any]) -> dict[str, Any]:
    """Recompute each parameter shard's assigned consumption interval."""
    intervals: dict[str, Any] = {}
    dp_counts: dict[int, int] = {}
    for rec in records:
        dp_counts[rec["dp_rank"]] = max(
            dp_counts.get(rec["dp_rank"], 0), rec["dp_sample_offset"] + 1
        )
    for shard in mapping["shards"]:
        dp = shard["dp_rank"]
        mb_indices = sorted({r["mb_index"] for r in records if r["dp_rank"] == dp})
        count = dp_counts.get(dp, 0)
        intervals[shard["shard_id"]] = {
            "shard_id": shard["shard_id"],
            "dp_rank": dp,
            "assigned_mb_indices": mb_indices,
            "assigned_sample_count": count,
            "interval_start_sample_offset": 0,
            "interval_end_sample_offset": count,
        }
    return intervals


def _attribute(kernel_rec: dict[str, Any], ref_rec: dict[str, Any]) -> tuple[str, str]:
    """Return (category, shard_id) for the first differing field."""
    shard_id = kernel_rec.get("data_shard_id") or ref_rec.get("data_shard_id") or "unknown"
    if kernel_rec.get("reordered_index") != ref_rec.get("reordered_index"):
        return "ORDER_MISMATCH", shard_id
    if kernel_rec.get("step_index") != ref_rec.get("step_index") or \
            kernel_rec.get("optimizer_step") != ref_rec.get("optimizer_step"):
        return "STEP_ASSIGNMENT_MISMATCH", shard_id
    if kernel_rec.get("dp_rank") != ref_rec.get("dp_rank"):
        return "DP_ASSIGNMENT_MISMATCH", shard_id
    if kernel_rec.get("mb_index") != ref_rec.get("mb_index") or \
            kernel_rec.get("slot_in_accum") != ref_rec.get("slot_in_accum") or \
            kernel_rec.get("mb_offset") != ref_rec.get("mb_offset"):
        return "MICROBATCH_PARTITION_MISMATCH", shard_id
    if kernel_rec.get("dp_sample_offset") != ref_rec.get("dp_sample_offset"):
        return "OFFSET_MISMATCH", shard_id
    if kernel_rec.get("assigned_param_shards") != ref_rec.get("assigned_param_shards"):
        return "SHARD_MEMBERSHIP_MISMATCH", shard_id
    return "FIELD_MISMATCH", shard_id


def compare_records(kernel_records: list[dict[str, Any]],
                    ref_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-sample comparison; report the first divergence and attribution."""
    kernel_by_id = {r["event_id"]: r for r in kernel_records}
    ref_by_id = {r["event_id"]: r for r in ref_records}

    kernel_ids = set(kernel_by_id)
    ref_ids = set(ref_by_id)
    missing_in_kernel = sorted(ref_ids - kernel_ids)
    extra_in_kernel = sorted(kernel_ids - ref_ids)

    # Exactly-once / single-step binding check on the kernel side.
    step_bindings: dict[str, set[int]] = {}
    for rec in kernel_records:
        step_bindings.setdefault(rec["event_id"], set()).add(int(rec["step_index"]))
    duplicate_step = sorted(
        eid for eid, steps in step_bindings.items() if len(steps) > 1
    )

    category_counts: dict[str, int] = {}
    divergences: list[dict[str, Any]] = []
    first_divergence: dict[str, Any] | None = None

    for event_id in sorted(ref_ids & kernel_ids):
        krec = kernel_by_id[event_id]
        rrec = ref_by_id[event_id]
        fields = ("reordered_index", "mb_index", "mb_offset", "step_index",
                  "optimizer_step", "dp_rank", "slot_in_accum", "dp_sample_offset",
                  "data_shard_id", "fragment_id", "arrival_seq", "event_ts")
        diffs = {f: {"kernel": krec.get(f), "reference": rrec.get(f)}
                 for f in fields if krec.get(f) != rrec.get(f)}
        if krec.get("assigned_param_shards") != rrec.get("assigned_param_shards"):
            diffs["assigned_param_shards"] = {
                "kernel": krec.get("assigned_param_shards"),
                "reference": rrec.get("assigned_param_shards"),
            }
        if diffs:
            category, shard_id = _attribute(krec, rrec)
            category_counts[category] = category_counts.get(category, 0) + 1
            divergence = {
                "event_id": event_id,
                "shard_id": shard_id,
                "attribution_category": category,
                "differing_fields": diffs,
            }
            divergences.append(divergence)
            if first_divergence is None:
                first_divergence = divergence

    for event_id in missing_in_kernel:
        category_counts["MISSING_SAMPLE"] = category_counts.get("MISSING_SAMPLE", 0) + 1
        if first_divergence is None:
            first_divergence = {
                "event_id": event_id, "shard_id": "unknown",
                "attribution_category": "MISSING_SAMPLE",
                "differing_fields": {"event_id": {"kernel": None, "reference": event_id}},
            }
    for event_id in extra_in_kernel:
        category_counts["EXTRA_SAMPLE"] = category_counts.get("EXTRA_SAMPLE", 0) + 1
        if first_divergence is None:
            first_divergence = {
                "event_id": event_id, "shard_id": "unknown",
                "attribution_category": "EXTRA_SAMPLE",
                "differing_fields": {"event_id": {"kernel": event_id, "reference": None}},
            }
    for event_id in duplicate_step:
        category_counts["STEP_DUPLICATE"] = category_counts.get("STEP_DUPLICATE", 0) + 1
        if first_divergence is None:
            first_divergence = {
                "event_id": event_id, "shard_id": "unknown",
                "attribution_category": "STEP_DUPLICATE",
                "differing_fields": {
                    "step_index": {"kernel": sorted(step_bindings[event_id]),
                                   "reference": "single step"}},
            }

    matched = len(ref_ids & kernel_ids) - len(divergences)
    return {
        "schema": "ropeway.reference_check.v1",
        "kernel_record_count": len(kernel_records),
        "reference_record_count": len(ref_records),
        "compared_sample_count": len(ref_ids & kernel_ids),
        "matched_sample_count": matched,
        "divergence_count": len(divergences) + len(missing_in_kernel)
                              + len(extra_in_kernel) + len(duplicate_step),
        "category_counts": category_counts,
        "missing_in_kernel": missing_in_kernel,
        "extra_in_kernel": extra_in_kernel,
        "duplicate_step_bindings": duplicate_step,
        "first_divergence": first_divergence,
        "per_sample_divergences": divergences[:50],
        "check_passed": (
            not divergences and not missing_in_kernel
            and not extra_in_kernel and not duplicate_step
        ),
    }


def compare_shard_intervals(kernel_intervals: dict[str, Any],
                            ref_intervals: dict[str, Any]) -> dict[str, Any]:
    mismatches = []
    for shard_id in sorted(set(kernel_intervals) | set(ref_intervals)):
        k = kernel_intervals.get(shard_id)
        r = ref_intervals.get(shard_id)
        if k is None or r is None:
            mismatches.append({"shard_id": shard_id, "reason": "interval missing"})
            continue
        for field in ("dp_rank", "assigned_mb_indices", "assigned_sample_count",
                      "interval_start_sample_offset", "interval_end_sample_offset"):
            if k.get(field) != r.get(field):
                mismatches.append({"shard_id": shard_id, "field": field,
                                   "kernel": k.get(field), "reference": r.get(field)})
    return {
        "shard_count": len(ref_intervals),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "passed": not mismatches,
    }


def divergence_detector_demo(kernel_records: list[dict[str, Any]],
                             config: dict[str, Any],
                             events: list[dict[str, Any]],
                             mapping: dict[str, Any]) -> dict[str, Any]:
    """Prove the checker catches injected defects and attributes categories."""
    ref = reference_records(events, config, mapping)
    mutated_step = [dict(r) for r in kernel_records]
    mutated_step[10] = dict(mutated_step[10], step_index=99, optimizer_step=99)
    step_report = compare_records(mutated_step, ref)

    mutated_order = [dict(r) for r in kernel_records]
    target = mutated_order[20]
    target["reordered_index"] = 12345
    order_report = compare_records(mutated_order, ref)

    duplicate = [dict(r) for r in kernel_records]
    duplicate[5] = dict(duplicate[5], step_index=duplicate[5]["step_index"] + 1)
    dup_report = compare_records(duplicate, ref)
    return {
        "injected_step_mismatch": {
            "expected_category": "STEP_ASSIGNMENT_MISMATCH",
            "detected_category": (step_report["first_divergence"] or {}).get(
                "attribution_category"),
            "detected_event_id": (step_report["first_divergence"] or {}).get("event_id"),
            "detected": step_report["divergence_count"] > 0,
        },
        "injected_order_mismatch": {
            "expected_category": "ORDER_MISMATCH",
            "detected_category": (order_report["first_divergence"] or {}).get(
                "attribution_category"),
            "detected_event_id": (order_report["first_divergence"] or {}).get("event_id"),
            "detected": order_report["divergence_count"] > 0,
        },
        "injected_duplicate_step": {
            "expected_category": "STEP_DUPLICATE_OR_STEP_MISMATCH",
            "detected_category": (dup_report["first_divergence"] or {}).get(
                "attribution_category"),
            "detected": dup_report["divergence_count"] > 0,
        },
    }
