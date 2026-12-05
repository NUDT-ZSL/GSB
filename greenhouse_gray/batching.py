"""Logical-time ordered mirror batch partition."""

from __future__ import annotations

from typing import Any

from .timeutils import format_logical_time


def build_mirror_batches(
    mirror_adjudications: list[dict[str, Any]],
    batch_capacity: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition mirror-selected adjudications into stable ordered batches.

    The returned ordered list is sorted by logical epoch and then message id.
    Each message appears in exactly one batch.
    """
    ordered = sorted(
        mirror_adjudications,
        key=lambda item: (
            int(item["message"]["logical_epoch_ms"]),
            str(item["message"]["message_id"]),
        ),
    )
    batches: list[dict[str, Any]] = []
    for start in range(0, len(ordered), batch_capacity):
        chunk = ordered[start : start + batch_capacity]
        batch_no = len(batches) + 1
        first_epoch = int(chunk[0]["message"]["logical_epoch_ms"])
        last_epoch = int(chunk[-1]["message"]["logical_epoch_ms"])
        batches.append(
            {
                "batch_no": batch_no,
                "batch_code": f"MB-{batch_no:04d}",
                "capacity": batch_capacity,
                "message_count": len(chunk),
                "message_ids": [item["message"]["message_id"] for item in chunk],
                "messages": [
                    {
                        "message_id": item["message"]["message_id"],
                        "terminal_id": item["message"]["terminal_id"],
                        "firmware_version": item["message"]["firmware_version"],
                        "config_digest": item["message"]["config_digest"],
                        "logical_time": item["message"]["logical_time"],
                        "logical_epoch_ms": item["message"]["logical_epoch_ms"],
                        "routing_bucket": item["routing"]["routing_bucket"],
                        "route_decision": item["routing"]["route_decision"],
                        "target_service_id": item["routing"]["target_service_id"],
                        "mirror_rule_id": item["mirror"]["mirror_rule_id"],
                        "mirror_sample": item["mirror"]["mirror_sample"],
                    }
                    for item in chunk
                ],
                "first_logical_time": format_logical_time(first_epoch),
                "last_logical_time": format_logical_time(last_epoch),
                "first_logical_epoch_ms": first_epoch,
                "last_logical_epoch_ms": last_epoch,
            }
        )
    return batches, ordered


def partition_integrity(batches: list[dict[str, Any]]) -> dict[str, Any]:
    all_ids: list[str] = []
    overlap: list[str] = []
    seen: set[str] = set()
    for batch in batches:
        for message_id in batch["message_ids"]:
            if message_id in seen:
                overlap.append(message_id)
            seen.add(message_id)
            all_ids.append(message_id)
    counts = [batch["message_count"] for batch in batches]
    return {
        "batch_count": len(batches),
        "total_assignments": len(all_ids),
        "unique_message_count": len(seen),
        "overlapping_message_ids": sorted(set(overlap)),
        "counts_match": all(
            batch["message_count"] == len(batch["message_ids"]) for batch in batches
        ),
        "batch_counts": counts,
        "sequence_monotonic": all(
            batches[index]["first_logical_epoch_ms"]
            <= batches[index + 1]["first_logical_epoch_ms"]
            for index in range(len(batches) - 1)
        ),
    }
