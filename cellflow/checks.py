from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from .config import TrackingConfig
from .geometry import overlap_area
from .models import ConsistencyIssue, EventRecord, TrackState


def run_consistency_checks(
    tracks: dict[str, TrackState],
    assignments: dict[tuple[int, int], str],
    instances_by_frame: dict[int, list[Any]],
    events: list[EventRecord],
    config: TrackingConfig,
    width: int,
    height: int,
) -> list[ConsistencyIssue]:
    issues: list[ConsistencyIssue] = []
    frame_count = max(instances_by_frame) + 1 if instances_by_frame else 0

    occupancy: dict[int, dict[int, set[str]]] = defaultdict(lambda: defaultdict(set))
    for (frame, instance_index), track_id in assignments.items():
        occupancy[frame][instance_index].add(track_id)
    for frame, by_instance in occupancy.items():
        for instance_index, track_ids in by_instance.items():
            if len(track_ids) > 1:
                issues.append(
                    ConsistencyIssue(
                        check_code="instance_multi_track_occupancy",
                        severity="critical",
                        frame_index=frame,
                        track_id=",".join(sorted(track_ids)),
                        instance_index=instance_index,
                        message=f"实例 #{instance_index} 在帧 {frame} 被多个轨迹占用",
                        suggested_action="检查贪心匹配代价与分水岭标签；禁止把同一实例分配给两条轨迹",
                        details={"track_ids": sorted(track_ids)},
                    )
                )

    event_track_types: dict[str, set[str]] = defaultdict(set)
    division_parents = {
        event.track_id for event in events if event.event_type == "division"
    }
    leave_tracks = {event.track_id for event in events if event.event_type == "leave"}
    enter_tracks = {event.track_id for event in events if event.event_type == "enter"}
    recovery_tracks = {
        event.track_id for event in events if event.event_type == "occlusion_recovery"
    }
    for event in events:
        if event.track_id:
            event_track_types[event.track_id].add(event.event_type)

    for track in sorted(tracks.values(), key=lambda item: item.track_id):
        ordered_frames = sorted(track.observations)
        for frame in ordered_frames:
            observation = track.observations[frame]
            mask = observation.instance.mask
            if mask.shape != (height, width) or not bool(mask.any()):
                issues.append(
                    ConsistencyIssue(
                        check_code="mask_outside_frame_or_empty",
                        severity="critical",
                        frame_index=frame,
                        track_id=track.track_id,
                        instance_index=observation.instance.index,
                        message="轨迹掩码形状与帧不一致或为空",
                        suggested_action="重新生成分割掩码并裁剪到图像边界内",
                        details={"shape": list(mask.shape)},
                    )
                )

        for previous_frame, frame in zip(ordered_frames, ordered_frames[1:]):
            previous_center = track.center_at(previous_frame)
            current_center = track.center_at(frame)
            displacement = float(
                ((current_center[0] - previous_center[0]) ** 2
                 + (current_center[1] - previous_center[1]) ** 2) ** 0.5
            )
            if frame - previous_frame == 1 and displacement > config.displacement_warning:
                issues.append(
                    ConsistencyIssue(
                        check_code="large_frame_displacement",
                        severity="warning",
                        frame_index=frame,
                        track_id=track.track_id,
                        message=(
                            f"轨迹 {track.track_id} 从帧 {previous_frame} 到 {frame} "
                            f"位移 {displacement:.2f} px，超过 {config.displacement_warning} px"
                        ),
                        suggested_action="回放相邻帧掩码，确认是否发生 ID 切换、错误匹配或快速运动",
                        details={
                            "previous_frame": previous_frame,
                            "displacement": round(displacement, 3),
                            "threshold": config.displacement_warning,
                        },
                    )
                )

        for frame, observation in sorted(track.observations.items()):
            if observation.match_method == "occlusion_recovery":
                issues.append(
                    ConsistencyIssue(
                        check_code="occlusion_gap_recovered",
                        severity="info",
                        frame_index=frame,
                        track_id=track.track_id,
                        message=(
                            f"轨迹 {track.track_id} 在遮挡/丢失后于帧 {frame} 恢复，"
                            f"位置距离 {observation.position_distance:.2f} px，"
                            f"描述符距离 {observation.descriptor_distance:.4f}"
                        ),
                        suggested_action="查看恢复帧与历史帧叠加掩码；若外观或位置不符，可下调恢复阈值并新建轨迹",
                        details={
                            "predicted_x": observation.predicted_x,
                            "predicted_y": observation.predicted_y,
                            "position_distance": observation.position_distance,
                            "descriptor_distance": observation.descriptor_distance,
                            "gap_frames": observation.recovery_gap_frames,
                        },
                    )
                )

        first_frame = track.first_frame
        last_frame = track.last_frame
        if first_frame > 0 and track.parent_track_id is None and track.track_id not in enter_tracks:
            issues.append(
                ConsistencyIssue(
                    check_code="track_started_inside_field",
                    severity="warning",
                    frame_index=first_frame,
                    track_id=track.track_id,
                    message=f"轨迹 {track.track_id} 在帧 {first_frame} 从视野内部开始且未判定为分裂子体",
                    suggested_action="检查前一帧是否漏分割、是否为遮挡恢复失败或新进入细胞",
                )
            )
        if (
            last_frame < frame_count - 1
            and track.track_id not in leave_tracks
            and track.track_id not in division_parents
        ):
            issues.append(
                ConsistencyIssue(
                    check_code="track_ended_inside_field",
                    severity="warning",
                    frame_index=last_frame,
                    track_id=track.track_id,
                    message=f"轨迹 {track.track_id} 在帧 {last_frame} 后中断且未判定离开或分裂",
                    suggested_action="回放中断前后帧，检查遮挡、粘连误并或恢复阈值；必要时人工续接",
                )
            )

        if track.division_count != sum(
            1 for event in events if event.event_type == "division" and event.track_id == track.track_id
        ):
            issues.append(
                ConsistencyIssue(
                    check_code="division_count_reconciliation",
                    severity="critical",
                    track_id=track.track_id,
                    message="轨迹分裂计数与分裂事件清单不一致",
                    suggested_action="重建事件清单并核对 division_count",
                )
            )
        if track.occlusion_count != sum(
            1
            for event in events
            if event.event_type == "occlusion_recovery" and event.track_id == track.track_id
        ):
            issues.append(
                ConsistencyIssue(
                    check_code="occlusion_count_reconciliation",
                    severity="critical",
                    track_id=track.track_id,
                    message="轨迹遮挡次数与恢复事件清单不一致",
                    suggested_action="核对恢复观测与 occlusion_recovery 事件",
                )
            )

    # Cross-track mask overlap in the same frame (segmentation regions should be disjoint).
    observations_by_frame: dict[int, list[TrackState]] = defaultdict(list)
    for track in tracks.values():
        for frame, observation in track.observations.items():
            observations_by_frame[frame].append(track)
    for frame, frame_tracks in observations_by_frame.items():
        for left_index, left_track in enumerate(frame_tracks):
            left_observation = left_track.observations[frame]
            for right_track in frame_tracks[left_index + 1 :]:
                right_observation = right_track.observations[frame]
                overlap = overlap_area(
                    left_observation.instance.mask, right_observation.instance.mask
                )
                if overlap > 0:
                    issues.append(
                        ConsistencyIssue(
                            check_code="cross_track_mask_overlap",
                            severity="warning",
                            frame_index=frame,
                            track_id=f"{left_track.track_id}|{right_track.track_id}",
                            message=f"帧 {frame} 两条轨迹掩码重叠 {overlap} 像素",
                            suggested_action="检查分水岭区域分配；重叠可能来自重复实例或错误续接",
                            details={"overlap_pixels": overlap},
                        )
                    )

    severity_order = {"critical": 0, "warning": 1, "info": 2}
    issues.sort(
        key=lambda issue: (
            severity_order.get(issue.severity, 9),
            issue.frame_index if issue.frame_index is not None else -1,
            issue.track_id or "",
            issue.check_code,
        )
    )
    return issues


def checklist_summary(issues: list[ConsistencyIssue]) -> dict[str, Any]:
    counts: dict[str, int] = defaultdict(int)
    by_check: dict[str, int] = defaultdict(int)
    for issue in issues:
        counts[issue.severity] += 1
        by_check[issue.check_code] += 1
    return {
        "total": len(issues),
        "by_severity": dict(counts),
        "by_check": dict(by_check),
        "has_critical": counts.get("critical", 0) > 0,
        "has_warning": counts.get("warning", 0) > 0,
    }
