from __future__ import annotations

import heapq
import re
from collections import defaultdict

from .models import (
    Artifact,
    NormalizedInputs,
    Replica,
    ReplicaEvent,
    ServiceLane,
    SwapRecord,
)
from .parsing import norm_key


_START_TYPES = {
    "swapstart", "start", "rolloutstart", "loading", "loadstart", "loadingstart",
    "开始", "换版开始", "加载开始",
}
_END_TYPES = {
    "swapend", "swapcomplete", "deployend", "loaded", "loadend", "ready", "activate",
    "activated", "success", "succeeded", "complete", "completed", "换版结束", "就绪",
    "加载完成", "激活",
}
_RECLAIM_TYPES = {
    "reclaim", "reclaimed", "recycle", "recycled", "unload", "unloaded", "retire",
    "retired", "exit", "exited", "stop", "stopped", "drain", "drained", "回收", "退出",
}
_FAIL_TYPES = {
    "failure", "failed", "fail", "error", "loaderror", "reject", "rejected", "invalid",
    "失败", "异常",
}
_RETRY_TYPES = {"retry", "retrying", "retrystart", "重试"}
_SWAP_TYPES = {"swap", "rollout", "deploy", "replacement", "replace", "换版", "替换"}
_SUCCESS_WORDS = {"success", "succeeded", "ok", "ready", "complete", "completed", "成功", "就绪"}
_FAILURE_WORDS = {
    "failure", "failed", "fail", "error", "rejected", "invalid", "mismatch", "missing",
    "incomplete", "corrupt", "失败", "异常", "不符", "缺失",
}


def _is_success(status: str) -> bool:
    status = norm_key(status)
    return any(word in status for word in _SUCCESS_WORDS)


def _is_failure(status: str) -> bool:
    status = norm_key(status)
    return any(word in status for word in _FAILURE_WORDS)


def _reason_from_text(text: str, fallback: str = "ARTIFACT_LOAD_FAILED") -> str:
    normalized = norm_key(text)
    if any(token in normalized for token in ("checksum", "digest", "sha", "校验")):
        return "ARTIFACT_CHECKSUM_MISMATCH"
    if any(token in normalized for token in ("shard", "fragmentmissing", "missingpiece", "分片")):
        return "ARTIFACT_SHARDS_MISSING"
    if any(token in normalized for token in ("vram", "memory", "显存")):
        return "VRAM_BUDGET_EXCEEDED"
    if "timeout" in normalized or "超时" in normalized:
        return "ARTIFACT_LOAD_TIMEOUT"
    return fallback


def _artifact_for(
    artifact_id: str,
    artifacts_by_id: dict[str, Artifact],
    replica: Replica,
    index: int,
) -> Artifact:
    artifact = artifacts_by_id.get(artifact_id)
    if artifact is not None:
        return artifact
    artifact = Artifact(
        artifact_id=artifact_id or f"artifact-{index + 1}",
        version=artifact_id or f"artifact-{index + 1}",
        rank=len(artifacts_by_id) + index,
    )
    artifacts_by_id[artifact.artifact_id] = artifact
    return artifact


def _eligible_artifact(
    artifact: Artifact,
    replica: Replica,
) -> tuple[bool, str, str]:
    if not artifact.serviceable:
        return False, artifact.reason_code or "ARTIFACT_NOT_SERVICEABLE", artifact.reason_detail
    if replica.vram_budget_mb > 0 and artifact.vram_mb > replica.vram_budget_mb + 1e-6:
        return (
            False,
            "VRAM_BUDGET_EXCEEDED",
            f"artifact footprint {artifact.vram_mb:.3f} MiB exceeds replica budget "
            f"{replica.vram_budget_mb:.3f} MiB",
        )
    return True, "", ""


def _swap_id(replica_id: str, index: int) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", replica_id)
    return f"swap-{safe}-{index:04d}"


def build_topology(
    inputs: NormalizedInputs,
    max_arrival_s: float,
) -> tuple[list[ServiceLane], list[SwapRecord], dict[str, Artifact]]:
    artifacts_by_id = {artifact.artifact_id: artifact for artifact in inputs.artifacts}
    if not artifacts_by_id:
        artifact = Artifact("artifact-default", "default", serviceable=True, initial=True)
        artifacts_by_id[artifact.artifact_id] = artifact
        inputs.artifacts.append(artifact)

    replicas_by_id = {replica.replica_id: replica for replica in inputs.replicas}
    events_by_replica: dict[str, list[ReplicaEvent]] = defaultdict(list)
    for event in inputs.events:
        replica_id = event.replica_id or inputs.replicas[0].replica_id
        events_by_replica[replica_id].append(event)

    base_s = min((request.arrival_s for request in inputs.requests), default=0.0) - 1.0
    large_end_s = max_arrival_s + max(
        (max(request.deadline_s for request in inputs.requests), 1.0),
        default=3600.0,
    ) + 86400.0
    ordered_artifacts = sorted(
        artifacts_by_id.values(),
        key=lambda item: (item.rank, item.artifact_id),
    )
    lanes: list[ServiceLane] = []
    swaps: list[SwapRecord] = []
    swap_counter: dict[str, int] = defaultdict(int)

    replica_ids = list(replicas_by_id)
    for input_replica in inputs.replicas:
        if input_replica.replica_id not in replica_ids:
            replica_ids.append(input_replica.replica_id)
    for replica_id in events_by_replica:
        if replica_id not in replica_ids:
            replica_ids.append(replica_id)

    for replica_id in replica_ids:
        replica = replicas_by_id.get(replica_id)
        if replica is None:
            replica = Replica(replica_id, "discovered", 0.0, 1)
            replicas_by_id[replica_id] = replica
        events = sorted(events_by_replica.get(replica_id, []), key=lambda item: item.time_s)
        ready_starts: list[tuple[float, str, str]] = []
        stop_times: dict[str, float] = {}
        failure_times: dict[str, list[float]] = defaultdict(list)
        success_times: dict[str, list[float]] = defaultdict(list)
        pending_starts: list[ReplicaEvent] = []
        replica_swaps: list[SwapRecord] = []
        explicit_success_activations: list[tuple[float, str, str]] = []

        for event in events:
            event_type = event.event_type
            new_id = event.new_artifact_id or event.artifact_id
            old_id = event.old_artifact_id
            event_start = event.start_s if event.start_s is not None else event.time_s
            event_end = event.end_s
            event_done = event.end_s if event.end_s is not None else event.time_s

            if event_type in _START_TYPES:
                pending_starts.append(event)
                continue

            if event_type in _SWAP_TYPES:
                if event_end is None:
                    if event.start_s is not None and event.start_s < event.time_s:
                        event_start, event_end = event.start_s, event.time_s
                    elif _is_failure(event.status) or event.reason:
                        event_start = event_start
                        event_end = event.time_s
                    else:
                        event_start = event_start
                        event_end = event.time_s
                if event_end < event_start:
                    event_start, event_end = event_end, event_start
                swap_counter[replica_id] += 1
                record = SwapRecord(
                    swap_id=_swap_id(replica_id, swap_counter[replica_id]),
                    replica_id=replica_id,
                    old_artifact_id=old_id,
                    new_artifact_id=new_id,
                    start_s=event_start,
                    end_s=event_end,
                    declared_status=event.status,
                    declared_reason=event.reason,
                )
                replica_swaps.append(record)
                if not _is_failure(event.status) and not _is_failure(norm_key(event.reason)):
                    success_times[new_id].append(event_end)
                    explicit_success_activations.append(
                        (event_end, new_id, record.swap_id)
                    )
                continue

            if event_type in _END_TYPES:
                matched: ReplicaEvent | None = None
                for index in range(len(pending_starts) - 1, -1, -1):
                    candidate = pending_starts[index]
                    candidate_new = candidate.new_artifact_id or candidate.artifact_id
                    candidate_old = candidate.old_artifact_id
                    if (not new_id or not candidate_new or candidate_new == new_id) and (
                        not old_id or not candidate_old or candidate_old == old_id
                    ):
                        matched = pending_starts.pop(index)
                        break
                if matched is not None:
                    start_at = matched.start_s if matched.start_s is not None else matched.time_s
                    swap_counter[replica_id] += 1
                    record = SwapRecord(
                        swap_id=_swap_id(replica_id, swap_counter[replica_id]),
                        replica_id=replica_id,
                        old_artifact_id=old_id or matched.old_artifact_id,
                        new_artifact_id=new_id or matched.new_artifact_id or matched.artifact_id,
                        start_s=start_at,
                        end_s=event_done,
                        declared_status=event.status or "success",
                        declared_reason=event.reason,
                    )
                    replica_swaps.append(record)
                    activation_id = record.new_artifact_id
                    if (
                        activation_id
                        and not _is_failure(event.status)
                        and not _is_failure(norm_key(event.reason))
                    ):
                        success_times[activation_id].append(event_done)
                        explicit_success_activations.append(
                            (event_done, activation_id, record.swap_id)
                        )
                elif (
                    new_id
                    and not _is_failure(event.status)
                    and not _is_failure(norm_key(event.reason))
                ):
                    success_times[new_id].append(event_done)
                    ready_starts.append((event_done, new_id, ""))
                continue

            if event_type in _RECLAIM_TYPES:
                artifact_id = event.artifact_id or event.new_artifact_id or event.old_artifact_id
                if artifact_id:
                    previous = stop_times.get(artifact_id, large_end_s)
                    stop_times[artifact_id] = min(previous, event_done)
                continue

            if event_type in _FAIL_TYPES:
                failed_artifact = new_id or event.artifact_id or old_id
                if failed_artifact:
                    failure_times[failed_artifact].append(event_done)
                if not new_id:
                    continue
                swap_counter[replica_id] += 1
                record = SwapRecord(
                    swap_id=_swap_id(replica_id, swap_counter[replica_id]),
                    replica_id=replica_id,
                    old_artifact_id=old_id,
                    new_artifact_id=new_id,
                    start_s=event_start,
                    end_s=event_done,
                    declared_status=event.status or "failed",
                    declared_reason=event.reason or event.status or "failed",
                    serviceable=False,
                    reason_code=_reason_from_text(event.reason or event.status),
                    reason_detail=event.reason or event.status or "load attempt failed",
                )
                replica_swaps.append(record)
                continue

            if event_type in _RETRY_TYPES:
                continue

        unrecovered_failures: dict[str, float] = {}
        for artifact_id, failed_times in failure_times.items():
            successful_times = success_times.get(artifact_id, [])
            unresolved = [
                failed_at
                for failed_at in failed_times
                if not any(
                    successful_at + 1e-9 >= failed_at
                    for successful_at in successful_times
                )
            ]
            if unresolved:
                unrecovered_failures[artifact_id] = min(unresolved)

        for pending in pending_starts:
            pending_new = pending.new_artifact_id or pending.artifact_id
            pending_old = pending.old_artifact_id
            if not pending_new:
                continue
            if pending_new not in artifacts_by_id:
                _artifact_for(pending_new, artifacts_by_id, replica, len(artifacts_by_id))
            artifact = artifacts_by_id[pending_new]
            start_at = pending.start_s if pending.start_s is not None else pending.time_s
            failed_at = unrecovered_failures.get(pending_new)
            pending_failed = (
                _is_failure(pending.status)
                or _is_failure(norm_key(pending.reason))
                or (failed_at is not None and failed_at >= start_at)
            )
            swap_counter[replica_id] += 1
            if pending_failed:
                record = SwapRecord(
                    swap_id=_swap_id(replica_id, swap_counter[replica_id]),
                    replica_id=replica_id,
                    old_artifact_id=pending_old,
                    new_artifact_id=pending_new,
                    start_s=start_at,
                    end_s=max(start_at, failed_at or pending.time_s),
                    declared_status=pending.status or "failed",
                    declared_reason=pending.reason,
                    serviceable=False,
                    reason_code=_reason_from_text(pending.reason or pending.status),
                    reason_detail=(
                        pending.reason or pending.status
                        or "load attempt did not reach a ready state"
                    ),
                )
                replica_swaps.append(record)
            else:
                load_ms = artifact.load_p95_ms or artifact.load_p50_ms
                end_at = start_at + max(0.0, load_ms) / 1000.0
                record = SwapRecord(
                    swap_id=_swap_id(replica_id, swap_counter[replica_id]),
                    replica_id=replica_id,
                    old_artifact_id=pending_old,
                    new_artifact_id=pending_new,
                    start_s=start_at,
                    end_s=end_at,
                    declared_status="success",
                    declared_reason="",
                )
                replica_swaps.append(record)
                success_times[pending_new].append(end_at)
                explicit_success_activations.append(
                    (end_at, pending_new, record.swap_id)
                )

        for swap in replica_swaps:
            if swap.old_artifact_id and swap.old_artifact_id not in artifacts_by_id:
                _artifact_for(swap.old_artifact_id, artifacts_by_id, replica, len(artifacts_by_id))
            if swap.new_artifact_id and swap.new_artifact_id not in artifacts_by_id:
                _artifact_for(swap.new_artifact_id, artifacts_by_id, replica, len(artifacts_by_id))

        activations: list[tuple[float, str, str]] = []
        activations.extend(explicit_success_activations)
        activations.extend(ready_starts)
        activations.sort(key=lambda item: (item[0], item[1]))

        if replica_swaps:
            earliest_swap = min(replica_swaps, key=lambda item: (item.start_s, item.swap_id))
            initial_old = earliest_swap.old_artifact_id
            if initial_old:
                already_active = any(
                    artifact_id == initial_old and activation_at <= earliest_swap.start_s + 1e-9
                    for activation_at, artifact_id, _ in activations
                )
                if not already_active:
                    activations.append((base_s, initial_old, ""))
                    activations.sort(key=lambda item: (item[0], item[1]))

        for swap in replica_swaps:
            if swap.new_artifact_id:
                artifact = artifacts_by_id[swap.new_artifact_id]
                eligible, reason, detail = _eligible_artifact(artifact, replica)
                if not eligible and swap.serviceable:
                    swap.serviceable = False
                    swap.reason_code = reason
                    swap.reason_detail = detail
                elif eligible and not swap.serviceable and not swap.declared_reason:
                    swap.serviceable = True
                    swap.reason_code = ""
                    swap.reason_detail = ""
                elif not swap.serviceable and not swap.reason_code:
                    swap.reason_code = _reason_from_text(
                        swap.declared_reason or swap.declared_status
                    )
            if _is_failure(swap.declared_status) or _is_failure(norm_key(swap.declared_reason)):
                swap.serviceable = False
                swap.reason_code = swap.reason_code or _reason_from_text(
                    swap.declared_reason or swap.declared_status
                )
                swap.reason_detail = swap.reason_detail or swap.declared_reason or swap.declared_status

        if not activations:
            first_swap_old = next(
                (swap.old_artifact_id for swap in replica_swaps if swap.old_artifact_id),
                "",
            )
            candidates = []
            if first_swap_old:
                candidates.append(artifacts_by_id[first_swap_old])
            candidates.extend(
                artifact
                for artifact in ordered_artifacts
                if artifact.initial and artifact.artifact_id not in {item.artifact_id for item in candidates}
            )
            candidates.extend(
                artifact
                for artifact in ordered_artifacts
                if not artifact.initial and artifact.artifact_id not in {item.artifact_id for item in candidates}
            )
            for candidate in candidates:
                eligible, _, _ = _eligible_artifact(candidate, replica)
                if eligible:
                    activations.append((base_s, candidate.artifact_id, ""))
                    break

        if not activations and ordered_artifacts:
            for candidate in ordered_artifacts:
                eligible, _, _ = _eligible_artifact(candidate, replica)
                if eligible:
                    activations.append((base_s, candidate.artifact_id, ""))
                    break

        raw_intervals: list[tuple[float, float, str, str]] = []
        for activation_at, artifact_id, swap_id in activations:
            artifact = artifacts_by_id.get(artifact_id)
            if artifact is None:
                continue
            eligible, _, _ = _eligible_artifact(artifact, replica)
            if not eligible:
                continue
            end_at = stop_times.get(artifact_id, large_end_s)
            later_failures = [
                failed_at
                for failed_at in failure_times.get(artifact_id, [])
                if failed_at > activation_at + 1e-9
            ]
            if later_failures:
                end_at = min(end_at, min(later_failures))
            raw_intervals.append((activation_at, end_at, artifact_id, swap_id))

        raw_intervals.sort(key=lambda item: (item[0], item[2]))
        deduped: list[tuple[float, float, str, str]] = []
        for start_at, end_at, artifact_id, swap_id in raw_intervals:
            if deduped:
                prev_start, prev_end, prev_artifact, prev_swap = deduped[-1]
                if artifact_id == prev_artifact and start_at <= prev_end + 1e-9:
                    deduped[-1] = (
                        min(prev_start, start_at),
                        max(prev_end, end_at),
                        prev_artifact,
                        prev_swap or swap_id,
                    )
                    continue
            deduped.append((start_at, end_at, artifact_id, swap_id))

        for index, (start_at, end_at, artifact_id, swap_id) in enumerate(deduped):
            if index + 1 < len(deduped):
                next_start = deduped[index + 1][0]
                if next_start < end_at:
                    end_at = max(start_at, next_start)
            if end_at <= start_at:
                continue
            artifact = artifacts_by_id[artifact_id]
            eligible, reason, detail = _eligible_artifact(artifact, replica)
            if not eligible:
                if not reason:
                    reason = "ARTIFACT_NOT_SERVICEABLE"
                for swap in replica_swaps:
                    if swap.new_artifact_id == artifact_id and swap.serviceable:
                        swap.serviceable = False
                        swap.reason_code = reason
                        swap.reason_detail = detail
                continue
            lane = ServiceLane(
                lane_id=f"lane-{replica_id}-{index:04d}-{artifact_id}",
                replica=replica,
                artifact=artifact,
                start_s=start_at,
                end_s=end_at,
                swap_id=swap_id,
                materialized_at_s=start_at if swap_id else None,
                next_slots=[start_at] * max(1, replica.max_concurrency),
            )
            lanes.append(lane)
            for swap in replica_swaps:
                if swap.swap_id == swap_id:
                    swap.lane_id = lane.lane_id

        for swap in replica_swaps:
            if swap.serviceable and not swap.lane_id:
                swap.serviceable = False
                swap.reason_code = "ARTIFACT_NOT_READY"
                swap.reason_detail = "no service window became ready for this artifact on the replica"
            if (
                swap.new_artifact_id
                and swap.serviceable
                and not _is_failure(swap.declared_status)
            ):
                fits = any(
                    lane.replica.replica_id == replica_id
                    and lane.artifact.artifact_id == swap.new_artifact_id
                    and lane.start_s <= swap.end_s + 1e-6
                    and lane.end_s > swap.end_s
                    for lane in lanes
                )
                if not fits:
                    swap.serviceable = False
                    swap.reason_code = "ARTIFACT_NOT_READY"
                    swap.reason_detail = "new artifact has no service window after activation"
            swaps.append(swap)

        replica_swaps = _consolidate_swaps(replica_swaps, lanes, replica_id)
        swaps = [
            swap for swap in swaps if swap.replica_id != replica_id
        ] + replica_swaps

    lanes.sort(key=lambda item: (item.start_s, item.replica.replica_id, item.artifact.rank))
    return lanes, swaps, artifacts_by_id


def heap_slot(lane: ServiceLane) -> None:
    heapq.heapify(lane.next_slots)


def _consolidate_swaps(
    swaps: list[SwapRecord],
    lanes: list[ServiceLane],
    replica_id: str,
) -> list[SwapRecord]:
    if len(swaps) <= 1:
        return swaps
    groups: dict[tuple[str, str], list[SwapRecord]] = defaultdict(list)
    for swap in swaps:
        groups[(swap.old_artifact_id, swap.new_artifact_id)].append(swap)

    consolidated: list[SwapRecord] = []
    replica_lanes = [
        lane for lane in lanes if lane.replica.replica_id == replica_id
    ]
    for (old_id, new_id), records in groups.items():
        failures = [
            item for item in records
            if not item.serviceable
            or _is_failure(item.declared_status)
            or _is_failure(norm_key(item.declared_reason))
        ]
        successes = [item for item in records if item not in failures]
        if not new_id:
            consolidated.extend(records)
            continue
        candidate_lanes = sorted(
            [lane for lane in replica_lanes if lane.artifact.artifact_id == new_id],
            key=lambda lane: lane.start_s,
        )
        if failures and candidate_lanes:
            latest_failure = max(item.end_s for item in failures)
            candidate_lanes = [
                lane for lane in candidate_lanes
                if lane.start_s + 1e-9 >= latest_failure
            ] or candidate_lanes
        lane = candidate_lanes[0] if candidate_lanes else None
        latest_failure = max((item.end_s for item in failures), default=float("-inf"))
        latest_success = max((item.end_s for item in successes), default=float("-inf"))
        recovered = bool(
            lane is not None
            and (
                latest_success + 1e-9 >= latest_failure
                or lane.start_s + 1e-9 >= latest_failure
            )
        )
        if recovered and lane is not None:
            base = min(records, key=lambda item: (item.start_s, item.swap_id))
            final = SwapRecord(
                swap_id=base.swap_id,
                replica_id=replica_id,
                old_artifact_id=old_id,
                new_artifact_id=new_id,
                start_s=min(item.start_s for item in records),
                end_s=lane.start_s,
                declared_status="success",
                declared_reason="",
                serviceable=True,
                reason_code="",
                reason_detail="",
                lane_id=lane.lane_id,
                retry_recovered=bool(failures),
            )
            lane.swap_id = final.swap_id
            consolidated.append(final)
        else:
            base = min(records, key=lambda item: (item.start_s, item.swap_id))
            failure_reason = next(
                (item.reason_code for item in failures if item.reason_code),
                "",
            )
            failure_detail = next(
                (item.reason_detail for item in failures if item.reason_detail),
                "",
            )
            base.start_s = min(item.start_s for item in records)
            base.end_s = max(item.end_s for item in records)
            base.serviceable = False
            base.reason_code = failure_reason or "ARTIFACT_NOT_READY"
            base.reason_detail = failure_detail or "no successful retry became ready"
            consolidated.append(base)
    consolidated.sort(key=lambda item: (item.start_s, item.swap_id))
    return consolidated

