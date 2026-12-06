"""Serve segment/epoch reads from the arbitrated committed view."""

from __future__ import annotations

from typing import Any

from .availability import AvailabilityTimeline


def execute_reads(
    requests: list[dict[str, Any]],
    manifest: dict[str, Any],
    visibility_objects: list[dict[str, Any]],
    primaries: dict[str, Any],
    shard_specs: dict[str, dict[str, Any]],
    timeline: AvailabilityTimeline,
    end_tick: int,
) -> list[dict[str, Any]]:
    responses: list[dict[str, Any]] = []
    for request in requests:
        tick = request["at_event"] if request["at_event"] is not None else end_tick
        matched = [
            obj
            for obj in visibility_objects
            if obj["segment_id"] == request["segment_id"]
            and obj["epoch_id"] == request["epoch_id"]
            and (
                request["object_key"] is None
                or obj["object_key"] == request["object_key"]
            )
        ]
        matched.sort(key=lambda obj: obj["object_key"])

        items: list[dict[str, Any]] = []
        degraded = False
        deleted_any = False
        for obj in matched:
            shard_id = obj["shard_id"]
            shard_primary = primaries["shards"].get(shard_id, {}).get("current_primary")
            primary_id = shard_primary["primary_id"] if shard_primary else None
            target_id = request["target_replica"] or primary_id
            appointment = (
                {
                    "term": shard_primary["term"],
                    "primary_id": shard_primary["primary_id"],
                    "commit_seq": shard_primary["commit_seq"],
                    "appointment_version_id": shard_primary.get("appointment_version_id"),
                }
                if shard_primary
                else None
            )

            if obj["status"] == "INVALID_OBJECT_REGISTRATION":
                items.append(
                    {
                        "object_key": obj["object_key"],
                        "shard_id": shard_id,
                        "status": "INVALID_OBJECT_REGISTRATION",
                        "deleted": False,
                        "visible_version": None,
                        "degraded": True,
                        "degraded_reason": "OBJECT_KEY_INVALID",
                        "primary_appointment": appointment,
                    }
                )
                degraded = True
                continue

            if obj["status"] == "NO_CONFIRMED_VERSION":
                items.append(
                    {
                        "object_key": obj["object_key"],
                        "shard_id": shard_id,
                        "status": "NO_VISIBLE_VERSION",
                        "deleted": False,
                        "visible_version": None,
                        "degraded": True,
                        "degraded_reason": "NO_QUORUM_CONFIRMED_VERSION",
                        "primary_appointment": appointment,
                    }
                )
                degraded = True
                continue

            baseline = (
                obj["effective_tombstone"]
                if obj["status"] == "DELETED"
                else obj["visible_version"]
            )
            baseline_id = baseline["version_id"]
            baseline_replicas = sorted(
                set(baseline["confirmed_replicas"] or baseline["source_replicas"])
                & set(shard_specs.get(shard_id, {}).get("replicas", []))
            )
            baseline_candidate = next(
                (
                    candidate
                    for candidate in obj.get("candidates", [])
                    if candidate["version_id"] == baseline_id
                ),
                None,
            )
            target_available = bool(
                target_id
                and timeline.is_operational(target_id, tick, shard_id)
            )
            target_matches = bool(
                baseline_candidate
                and target_id in baseline_candidate["source_replicas"]
                and target_available
            )

            if target_id is None:
                degraded_reason = "NO_LEGAL_PRIMARY"
            elif not target_available:
                degraded_reason = "TARGET_REPLICA_UNREACHABLE"
            elif not target_matches:
                degraded_reason = "TARGET_REPLICA_STALE_OR_MISSING"
            else:
                degraded_reason = None

            answer_replicas = []
            if target_matches:
                answer_replicas = [target_id]
            else:
                reachable_holders = [
                    replica
                    for replica in baseline_replicas
                    if timeline.is_operational(replica, tick, shard_id)
                ]
                if reachable_holders:
                    answer_replicas = reachable_holders
                elif baseline_replicas:
                    answer_replicas = ["QUORUM_COMMIT_RECORD"]
                    if degraded_reason:
                        degraded_reason += "+ALL_BASELINE_HOLDERS_UNREACHABLE"
                    else:
                        degraded_reason = "ALL_BASELINE_HOLDERS_UNREACHABLE"
                else:
                    answer_replicas = ["QUORUM_COMMIT_RECORD"]

            item_degraded = degraded_reason is not None
            degraded = degraded or item_degraded
            if obj["status"] == "DELETED":
                deleted_any = True
                item = {
                    "object_key": obj["object_key"],
                    "shard_id": shard_id,
                    "status": "DELETED",
                    "deleted": True,
                    "tombstone": True,
                    "visible_version": None,
                    "deletion_explanation": obj["deletion_explanation"],
                    "covered_version_ids": [
                        item["version_id"] for item in obj["covered_versions"]
                    ],
                    "answer_replicas": answer_replicas,
                    "target_replica": target_id,
                    "degraded": item_degraded,
                    "degraded_reason": degraded_reason,
                    "fallback_to_older_epoch_allowed": False,
                    "primary_appointment": appointment,
                }
            else:
                item = {
                    "object_key": obj["object_key"],
                    "shard_id": shard_id,
                    "status": "VISIBLE",
                    "deleted": False,
                    "tombstone": False,
                    "visible_version": {
                        "version_id": baseline_id,
                        "term": baseline["term"],
                        "commit_seq": baseline["commit_seq"],
                        "content_digest": baseline["content_digest"],
                        "confirmed_replicas": baseline["confirmed_replicas"],
                    },
                    "answer_replicas": answer_replicas,
                    "target_replica": target_id,
                    "degraded": item_degraded,
                    "degraded_reason": degraded_reason,
                    "primary_appointment": appointment,
                }
            items.append(item)

        if not items and request["object_key"] is not None:
            object_entry = manifest["object_index"].get(
                (
                    request["segment_id"],
                    request["epoch_id"],
                    request["object_key"],
                )
            )
            if object_entry is None:
                items.append(
                    {
                        "object_key": request["object_key"],
                        "status": "NOT_REGISTERED",
                        "deleted": False,
                        "visible_version": None,
                        "degraded": True,
                        "degraded_reason": "OBJECT_KEY_NOT_REGISTERED",
                    }
                )
                degraded = True

        status = "EMPTY"
        if any(item["status"] == "DELETED" for item in items):
            status = "DELETED"
        elif items:
            status = "VISIBLE"
        if degraded:
            status = f"{status}_DEGRADED" if items else "DEGRADED"
        responses.append(
            {
                "request_id": request["request_id"],
                "segment_id": request["segment_id"],
                "epoch_id": request["epoch_id"],
                "target_replica": request["target_replica"],
                "at_event": tick,
                "status": status,
                "degraded": degraded,
                "deleted": deleted_any,
                "no_older_epoch_fallback": bool(deleted_any),
                "objects": items,
            }
        )
    return responses
