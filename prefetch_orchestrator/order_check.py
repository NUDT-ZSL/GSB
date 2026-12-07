"""Serial reference schedule and sample-consumption order comparison."""

from __future__ import annotations

from typing import Any

from .model import AssembledQueue, digest


def serial_reference(
    queue: AssembledQueue,
    compute_durations: list[int],
    comm_durations: list[int],
) -> dict[str, Any]:
    """Build a no-overlap serial execution over the exact same queue."""

    steps: list[dict[str, Any]] = []
    previous_end = 0
    for step, batch in enumerate(queue.batches):
        prefetch_start = max(previous_end, batch.readiness)
        prefetch_end = prefetch_start + batch.load_duration
        consume_time = prefetch_end
        compute_end = consume_time + compute_durations[step]
        comm_end = compute_end + comm_durations[step]
        steps.append(
            {
                "step": step,
                "batch_id": batch.batch_id,
                "prefetch_start": prefetch_start,
                "prefetch_end": prefetch_end,
                "consume_time": consume_time,
                "compute_end": compute_end,
                "comm_start": compute_end,
                "comm_end": comm_end,
                "sample_count": batch.sample_count,
                "segment_ids": list(batch.segment_ids),
                "sample_identities": [
                    list(sample.identity()) for sample in batch.samples
                ],
            }
        )
        previous_end = comm_end
    return {
        "mode": "serial_no_overlap",
        "steps": steps,
        "timeline_end": previous_end,
        "queue_digest": digest(
            [step["sample_identities"] for step in steps]
        ),
    }


def compare_consumption_order(
    overlap_simulation: dict[str, Any],
    serial: dict[str, Any],
) -> dict[str, Any]:
    """Compare per-step and global sample order against the serial reference."""

    parallel_steps = overlap_simulation["steps"]
    serial_steps = serial["steps"]
    mismatches: list[dict[str, Any]] = []
    parallel_global: list[dict[str, Any]] = []
    serial_global: list[dict[str, Any]] = []

    for parallel_step, serial_step in zip(parallel_steps, serial_steps):
        step = parallel_step["step"]
        parallel_ids = [
            [
                sample["terminal_id"],
                sample["segment_id"],
                sample["recording_id"],
                sample["annotation"],
            ]
            for sample in parallel_step["consume"]["samples"]
        ]
        serial_ids = serial_step["sample_identities"]
        for identity in parallel_ids:
            parallel_global.append(
                {"step": step, "identity": identity}
            )
        for identity in serial_ids:
            serial_global.append(
                {"step": step, "identity": identity}
            )

        first_mismatch = None
        for position, (left, right) in enumerate(zip(parallel_ids, serial_ids)):
            if left != right:
                first_mismatch = {
                    "position": position,
                    "parallel_identity": left,
                    "serial_identity": right,
                }
                break
        if first_mismatch is None and len(parallel_ids) != len(serial_ids):
            first_mismatch = {
                "position": min(len(parallel_ids), len(serial_ids)),
                "parallel_identity": (
                    parallel_ids[min(len(parallel_ids), len(serial_ids))]
                    if min(len(parallel_ids), len(serial_ids)) < len(parallel_ids)
                    else None
                ),
                "serial_identity": (
                    serial_ids[min(len(parallel_ids), len(serial_ids))]
                    if min(len(parallel_ids), len(serial_ids)) < len(serial_ids)
                    else None
                ),
            }
        if first_mismatch is not None:
            mismatches.append(
                {
                    "step": step,
                    "batch_id": parallel_step["consume"]["batch_id"],
                    "kind": "reorder_or_content_mismatch",
                    "first_mismatch_position": first_mismatch["position"],
                    "parallel_identity": first_mismatch["parallel_identity"],
                    "serial_identity": first_mismatch["serial_identity"],
                }
            )

        if parallel_step["consume"]["batch_id"] != serial_step["batch_id"]:
            mismatches.append(
                {
                    "step": step,
                    "batch_id": parallel_step["consume"]["batch_id"],
                    "kind": "batch_mismatch",
                    "first_mismatch_position": 0,
                    "parallel_identity": parallel_step["consume"]["batch_id"],
                    "serial_identity": serial_step["batch_id"],
                }
            )

    duplicate_counts: dict[str, int] = {}
    duplicate_items: list[dict[str, Any]] = []
    for item in parallel_global:
        key = digest(item["identity"])
        duplicate_counts[key] = duplicate_counts.get(key, 0) + 1
        if duplicate_counts[key] == 2:
            duplicate_items.append(
                {
                    "step": item["step"],
                    "identity": item["identity"],
                    "kind": "duplicate_consumption",
                }
            )
    duplicate_steps = sorted({item["step"] for item in duplicate_items})

    global_mismatch = None
    for position, (left, right) in enumerate(
        zip(parallel_global, serial_global)
    ):
        if left["identity"] != right["identity"]:
            global_mismatch = {
                "position": position,
                "parallel_step": left["step"],
                "parallel_identity": left["identity"],
                "serial_step": right["step"],
                "serial_identity": right["identity"],
            }
            break

    consistent = (
        not mismatches
        and not duplicate_items
        and len(parallel_global) == len(serial_global)
    )
    return {
        "consistent": consistent,
        "mismatched_steps": sorted({item["step"] for item in mismatches}),
        "mismatches": mismatches,
        "duplicate_consumption_steps": duplicate_steps,
        "duplicate_consumptions": duplicate_items,
        "first_global_mismatch": global_mismatch,
        "parallel_consumed_sample_count": len(parallel_global),
        "serial_consumed_sample_count": len(serial_global),
        "parallel_order_digest": digest([item["identity"] for item in parallel_global]),
        "serial_order_digest": digest([item["identity"] for item in serial_global]),
        "checks": [
            {
                "name": "global_sample_order",
                "ok": not global_mismatch
                and len(parallel_global) == len(serial_global),
            },
            {"name": "no_reordered_steps", "ok": not mismatches},
            {"name": "no_duplicate_consumption", "ok": not duplicate_items},
        ],
    }
