"""Post-recovery repair planning and conflicting-branch detection."""

from __future__ import annotations

from typing import Any

from .availability import AvailabilityTimeline
from .versions import divergent_accepted_groups


def _local_record_at(
    records: list[dict[str, Any]],
    replica_id: str,
    version_id: str | None = None,
    tick_limit: int | None = None,
    required_min_tick: int | None = None,
) -> dict[str, Any] | None:
    matches = []
    for record in records:
        if not record["_valid"] or record["replica_id"] != replica_id:
            continue
        if version_id is not None and record["_version_id"] != version_id:
            continue
        if tick_limit is not None and record["event_index"] > tick_limit:
            continue
        if required_min_tick is not None and record["event_index"] < required_min_tick:
            continue
        matches.append(record)
    if not matches:
        return None
    return max(
        matches,
        key=lambda record: (
            record["commit_seq"],
            0 if record["tombstone"] else 1,
            record["term"],
            record["_version_id"] or "",
        ),
    )


def _candidate_summary(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "version_id": candidate["version_id"],
        "term": candidate["term"],
        "commit_seq": candidate["commit_seq"],
        "tombstone": candidate["tombstone"],
        "content_digest": candidate["content_digest"],
        "source_replicas": candidate["source_replicas"],
        "confirmed_replicas": candidate["confirmed_replicas"],
        "legal_primary": candidate["legal_primary"],
    }


def find_conflicts(
    visibility_objects: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    primaries: dict[str, Any],
    timeline: AvailabilityTimeline,
) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    divergent_groups = divergent_accepted_groups(candidates)
    for obj in visibility_objects:
        key = (obj["segment_id"], obj["epoch_id"], obj["object_key"])
        unique_divergent = divergent_groups.get(key)
        if not unique_divergent:
            continue

        winner = (
            obj["visible_version"] or obj["effective_tombstone"]
            if obj["status"] in {"VISIBLE", "DELETED"}
            else None
        )
        current_primary = primaries["shards"].get(obj["shard_id"], {}).get(
            "current_primary"
        )
        partition_evidence = []
        candidate_map = {
            candidate["version_id"]: candidate for candidate in unique_divergent
        }
        for candidate in unique_divergent:
            for replica_id, tick in sorted(candidate.get("received_at", {}).items()):
                groups = timeline.partition_groups_at(tick, obj["shard_id"])
                if groups is not None:
                    partition_evidence.append(
                        {
                            "version_id": candidate["version_id"],
                            "replica_id": replica_id,
                            "event_index": tick,
                            "partition_groups": groups,
                        }
                    )
        conflicts.append(
            {
                "segment_id": obj["segment_id"],
                "epoch_id": obj["epoch_id"],
                "object_key": obj["object_key"],
                "shard_id": obj["shard_id"],
                "conflict_type": "CONCURRENT_QUORUM_CONFIRMED_BRANCHES",
                "candidates": [
                    _candidate_summary(candidate)
                    for candidate in sorted(
                        candidate_map.values(),
                        key=lambda item: (item["term"], item["commit_seq"], item["version_id"]),
                    )
                ],
                "winner_version_id": winner["version_id"] if winner else None,
                "winner_primary": (
                    current_primary["primary_id"] if current_primary else None
                ),
                "winner_reason": "CURRENT_LEGAL_PRIMARY_COMMITTED_VERSION_WINS",
                "resolution": "PRIMARY_VERSION_WINS",
                "silent_overwrite": False,
                "partition_evidence": partition_evidence,
                "had_active_partition_receipt": bool(partition_evidence),
            }
        )
    return conflicts


def plan_repairs(
    manifest: dict[str, Any],
    records: list[dict[str, Any]],
    visibility_objects: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    shard_specs: dict[str, dict[str, Any]],
    primaries: dict[str, Any],
    timeline: AvailabilityTimeline,
) -> dict[str, Any]:
    end_tick = max(
        [timeline.last_event_index]
        + [record["event_index"] for record in records if record["_valid"]]
        + [0]
    )
    conflicts = find_conflicts(visibility_objects, candidates, primaries, timeline)
    conflict_keys = {
        (item["segment_id"], item["epoch_id"], item["object_key"]): item
        for item in conflicts
    }

    items: list[dict[str, Any]] = []
    baseline_by_shard: dict[str, dict[str, str]] = {}
    primary_missing_baseline: list[dict[str, Any]] = []
    for obj in visibility_objects:
        if obj["status"] not in {"VISIBLE", "DELETED"}:
            continue
        key = (obj["segment_id"], obj["epoch_id"], obj["object_key"])
        baseline = obj["visible_version"] or obj["effective_tombstone"]
        if not baseline:
            continue
        shard_id = obj["shard_id"]
        baseline_version_id = baseline["version_id"]
        baseline_map = baseline_by_shard.setdefault(shard_id, {})
        baseline_key = (
            f"{obj['segment_id']}|{obj['epoch_id']}|{obj['object_key']}"
        )
        baseline_map[baseline_key] = baseline_version_id
        baseline_tick = baseline["ack_deadline"]
        shard_primary = primaries["shards"].get(shard_id, {}).get("current_primary")
        primary_id = shard_primary["primary_id"] if shard_primary else None
        if primary_id and not _local_record_at(
            records, primary_id, baseline_version_id
        ):
            primary_missing_baseline.append(
                {
                    "shard_id": shard_id,
                    "primary_id": primary_id,
                    "version_id": baseline_version_id,
                    "object_key": obj["object_key"],
                    "warning": "LEGAL_PRIMARY_DOES_NOT_HOLD_BASELINE_VERSION",
                }
            )

        for replica_id in shard_specs.get(shard_id, {}).get("replicas", []):
            had_at_baseline = _local_record_at(
                records, replica_id, baseline_version_id, tick_limit=baseline_tick
            )
            if had_at_baseline:
                continue
            before = _local_record_at(
                records, replica_id, tick_limit=baseline_tick
            )
            recovery_tick = timeline.latest_recovery_tick(shard_id, replica_id)
            required_tick = max(recovery_tick, baseline_tick)
            repaired_record = _local_record_at(
                records,
                replica_id,
                baseline_version_id,
                required_min_tick=required_tick,
            )
            replica_available = timeline.is_operational(
                replica_id, end_tick, shard_id
            )
            replica_partitioned = timeline.is_partitioned(
                replica_id, end_tick, shard_id
            )
            receipt_reachable = bool(
                repaired_record is not None
                and (
                    primary_id is None
                    or timeline.can_communicate(
                        primary_id,
                        replica_id,
                        repaired_record["event_index"],
                        shard_id,
                    )
                )
            )
            repaired = (
                repaired_record is not None
                and replica_available
                and receipt_reachable
            )
            if repaired:
                status = "REPAIRED"
                retry_reason = None
            elif not replica_available:
                status = "RETRY_REQUIRED"
                retry_reason = "REPLICA_UNAVAILABLE_AT_END"
            elif replica_partitioned:
                status = "RETRY_REQUIRED"
                retry_reason = "REPLICA_PARTITIONED_AT_END"
            elif repaired_record is not None:
                status = "RETRY_REQUIRED"
                retry_reason = "REPAIR_RECEIPT_PARTITIONED_FROM_PRIMARY"
            else:
                status = "RETRY_REQUIRED"
                retry_reason = "BASELINE_NOT_REPLICATED"

            conflict = conflict_keys.get(key)
            before_version_id = before["_version_id"] if before else None
            item = {
                "segment_id": obj["segment_id"],
                "epoch_id": obj["epoch_id"],
                "object_key": obj["object_key"],
                "shard_id": shard_id,
                "replica_id": replica_id,
                "baseline_primary": primary_id,
                "baseline_version_id": baseline_version_id,
                "baseline_commit_seq": baseline["commit_seq"],
                "baseline_term": baseline["term"],
                "before_version_id": before_version_id,
                "before_content_digest": (
                    None if before and before["tombstone"] else (
                        before["content_digest"] if before else None
                    )
                ),
                "before_tombstone": bool(before and before["tombstone"]),
                "after_version_id": baseline_version_id,
                "after_content_digest": (
                    None if baseline["tombstone"] else baseline["content_digest"]
                ),
                "after_tombstone": bool(baseline["tombstone"]),
                "status": status,
                "retry_required": not repaired,
                "retry_reason": retry_reason,
                "required_after_tick": required_tick,
                "repaired_at_tick": (
                    repaired_record["event_index"] if repaired_record else None
                ),
                "conflict": (
                    {
                        "conflict_type": conflict["conflict_type"],
                        "winner_version_id": conflict["winner_version_id"],
                        "resolution": conflict["resolution"],
                    }
                    if conflict
                    else None
                ),
                "resolution": (
                    "PRIMARY_VERSION_WINS"
                    if conflict
                    else ("TOMBSTONE_REPAIR" if baseline["tombstone"] else "COPY_BASELINE")
                ),
            }
            items.append(item)

    retry_replica_ids = sorted({item["replica_id"] for item in items if item["retry_required"]})
    repaired_replica_ids = sorted(
        {item["replica_id"] for item in items if item["status"] == "REPAIRED"}
    )
    return {
        "baseline_version_ids": baseline_by_shard,
        "items": items,
        "conflicts": conflicts,
        "retry_replica_ids": retry_replica_ids,
        "repaired_replica_ids": repaired_replica_ids,
        "primary_missing_baseline": primary_missing_baseline,
        "summary": {
            "repair_item_count": len(items),
            "repaired_count": sum(1 for item in items if item["status"] == "REPAIRED"),
            "retry_count": sum(1 for item in items if item["retry_required"]),
            "conflict_count": len(conflicts),
        },
    }
