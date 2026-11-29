"""Local revision application, dependency closure, and incremental recomputation."""

from __future__ import annotations

import copy
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

from .engine import (
    build_report,
    compare_frame_results,
    compile_project,
    frame_result_sha256,
)
from .generator import project_frame_count, route_layout
from .geometry import polyline_length
from .models import (
    BusinessError,
    CompiledProject,
    ParadeProject,
    TRIGGER_EVENT_KINDS,
)
from .utils import (
    canonical_json,
    compute_project_fingerprint,
    r6,
)
from .validation import TOL, validate_project


@dataclass
class RevisionOutcome:
    project: ParadeProject | None
    revision: dict[str, Any]
    errors: list[BusinessError] = field(default_factory=list)
    change_summary: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImpactClosure:
    segments: set[str] = field(default_factory=set)
    triggers: set[str] = field(default_factory=set)
    devices: set[str] = field(default_factory=set)
    scenes: set[str] = field(default_factory=set)
    zones: set[str] = field(default_factory=set)
    conflicts: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "segments": sorted(self.segments),
            "triggers": sorted(self.triggers),
            "devices": sorted(self.devices),
            "scenes": sorted(self.scenes),
            "zones": sorted(self.zones),
            "conflicts": sorted(self.conflicts),
        }


def _error(
    code: str,
    message: str,
    path: str = "",
    details: dict[str, Any] | None = None,
) -> BusinessError:
    return BusinessError(code, message, path, details or {})


def _require_changes(revision: dict[str, Any]) -> dict[str, Any] | None:
    changes = revision.get("changes")
    if not isinstance(changes, dict) or not changes:
        return None
    return changes


def _resize_audience_slices(project: ParadeProject) -> None:
    if not project.audience_slices:
        return
    frame_count = project_frame_count(project)
    slices = sorted(project.audience_slices, key=lambda item: item.start_frame)
    kept = [item for item in slices if item.start_frame < frame_count]
    if not kept:
        kept = [slices[0]]
        kept[0].start_frame = 0
    for item in kept:
        item.end_frame = min(item.end_frame, frame_count)
    if kept[-1].end_frame < frame_count:
        kept[-1].end_frame = frame_count
    project.audience_slices = kept


def apply_revision(project: ParadeProject, revision: dict[str, Any]) -> RevisionOutcome:
    if not isinstance(revision, dict):
        return RevisionOutcome(
            None,
            revision if isinstance(revision, dict) else {},
            [_error("E043_REVISION_INVALID", "修订条目必须是对象")],
        )
    kind = revision.get("kind")
    target = revision.get("target")
    if not kind:
        return RevisionOutcome(
            None,
            revision,
            [_error("E043_REVISION_INVALID", "修订条目缺少 kind", "kind")],
        )
    if not target:
        return RevisionOutcome(
            None,
            revision,
            [_error("E041_REVISION_DEPENDENCY_MISSING", "修订条目缺少 target 依赖声明", "target")],
        )

    updated = copy.deepcopy(project)
    old_fingerprint = project.fingerprint
    summary: dict[str, Any] = {"kind": kind, "target": target}
    trigger_by_id = {trigger.id: trigger for trigger in updated.triggers}
    device_by_id = {device.id: device for device in updated.devices}
    zone_by_id = {zone.id: zone for zone in updated.response_zones}
    scene_by_id = {scene.id: scene for scene in updated.lighting_scenes}
    conflict_by_id = {conflict.id: conflict for conflict in updated.conflicts}

    if kind == "trigger_update":
        trigger = trigger_by_id.get(target)
        if trigger is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E040_REVISION_TARGET_MISSING", f"触发点 {target} 不存在", "target")],
            )
        changes = _require_changes(revision)
        if changes is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E043_REVISION_INVALID", "trigger_update 缺少 changes", "changes")],
            )
        allowed = {
            "priority",
            "delay_frames",
            "duration_frames",
            "device_id",
            "audio_channels",
            "light_fixtures",
            "lighting_scene_id",
            "response_zone_id",
            "local_mileage_m",
            "window_before_m",
            "window_after_m",
            "trigger_type",
        }
        unknown = sorted(set(changes) - allowed)
        if unknown:
            return RevisionOutcome(
                None,
                revision,
                [
                    _error(
                        "E047_REVISION_CHANGE_UNKNOWN",
                        "修订包含未声明的依赖字段",
                        "changes",
                        {"unknown_fields": unknown},
                    )
                ],
            )
        layout, _ = route_layout(updated)
        segment_layout = layout.get(trigger.segment_id)
        for field_name, value in changes.items():
            if field_name in {
                "priority",
                "delay_frames",
                "duration_frames",
                "audio_channels",
                "light_fixtures",
            }:
                if not isinstance(value, int):
                    return RevisionOutcome(
                        None,
                        revision,
                        [
                            _error(
                                "E043_REVISION_INVALID",
                                f"{field_name} 必须是整数",
                                f"changes.{field_name}",
                            )
                        ],
                    )
            if field_name in {"window_before_m", "window_after_m", "local_mileage_m"}:
                if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                    return RevisionOutcome(
                        None,
                        revision,
                        [
                            _error(
                                "E043_REVISION_INVALID",
                                f"{field_name} 必须是有限数值",
                                f"changes.{field_name}",
                            )
                        ],
                    )
        if "device_id" in changes:
            next_device = changes["device_id"]
            if not next_device or next_device not in device_by_id:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E041_REVISION_DEPENDENCY_MISSING",
                            f"修订声明的设备依赖不存在: {next_device}",
                            "changes.device_id",
                            {"missing_device_id": next_device},
                        )
                    ],
                )
            trigger.device_id = next_device
        if "lighting_scene_id" in changes:
            next_scene = changes["lighting_scene_id"]
            if next_scene is not None and next_scene not in scene_by_id:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E041_REVISION_DEPENDENCY_MISSING",
                            f"修订声明的灯光场景依赖不存在: {next_scene}",
                            "changes.lighting_scene_id",
                            {"missing_scene_id": next_scene},
                        )
                    ],
                )
            trigger.lighting_scene_id = next_scene
        if "response_zone_id" in changes:
            next_zone = changes["response_zone_id"]
            if next_zone is not None and next_zone not in zone_by_id:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E041_REVISION_DEPENDENCY_MISSING",
                            f"修订声明的响应区依赖不存在: {next_zone}",
                            "changes.response_zone_id",
                            {"missing_zone_id": next_zone},
                        )
                    ],
                )
            trigger.response_zone_id = next_zone
        if "local_mileage_m" in changes:
            assert segment_layout is not None
            next_local = float(changes["local_mileage_m"])
            if next_local < -TOL or next_local > segment_layout["length"] + TOL:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E042_REVISION_CLIPPED",
                            "触发点修订位置被裁出所属巡游段",
                            "changes.local_mileage_m",
                            {
                                "trigger_id": trigger.id,
                                "segment_id": trigger.segment_id,
                                "segment_length_m": r6(segment_layout["length"]),
                                "requested_local_mileage_m": r6(next_local),
                            },
                        )
                    ],
                )
            trigger.local_mileage_m = next_local
            trigger.at_mileage_m = segment_layout["start"] + next_local
        if "trigger_type" in changes:
            format_type = changes["trigger_type"]
            if format_type not in TRIGGER_EVENT_KINDS:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E041_REVISION_DEPENDENCY_MISSING",
                            f"触发类型依赖不存在: {format_type}",
                            "changes.trigger_type",
                        )
                    ],
                )
            trigger.trigger_type = format_type
            trigger.event_kind = TRIGGER_EVENT_KINDS[format_type]
        for field_name in (
            "priority",
            "delay_frames",
            "duration_frames",
            "audio_channels",
            "light_fixtures",
            "window_before_m",
            "window_after_m",
        ):
            if field_name in changes:
                setattr(trigger, field_name, changes[field_name])
        summary["changed_fields"] = sorted(changes)

    elif kind == "route_update":
        segment = next(
            (item for item in updated.route_segments if item.id == target),
            None,
        )
        if segment is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E040_REVISION_TARGET_MISSING", f"巡游段 {target} 不存在", "target")],
            )
        changes = _require_changes(revision)
        if changes is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E043_REVISION_INVALID", "route_update 缺少 changes", "changes")],
            )
        old_length = polyline_length(segment.points)
        old_layout, _ = route_layout(updated)
        if "points" in changes:
            raw_points = changes["points"]
        elif "point_index" in changes and "point" in changes:
            point_index = changes["point_index"]
            if not isinstance(point_index, int) or not 0 <= point_index < len(segment.points):
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E043_REVISION_INVALID",
                            "point_index 超出折线点范围",
                            "changes.point_index",
                        )
                    ],
                )
            raw_points = list(segment.points)
            raw_points[point_index] = changes["point"]
        else:
            return RevisionOutcome(
                None,
                revision,
                [
                    _error(
                        "E041_REVISION_DEPENDENCY_MISSING",
                        "route_update 缺少 points 或 point_index/point 依赖声明",
                        "changes",
                    )
                ],
            )
        if not isinstance(raw_points, list) or len(raw_points) < 2:
            return RevisionOutcome(
                None,
                revision,
                [_error("E043_REVISION_INVALID", "路线折线至少需要两个点", "changes.points")],
            )
        points = []
        for index, point in enumerate(raw_points):
            if (
                not isinstance(point, (list, tuple))
                or len(point) != 2
                or not all(isinstance(value, (int, float)) for value in point)
            ):
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E043_REVISION_INVALID",
                            "路线点必须是二维数值坐标",
                            f"changes.points[{index}]",
                        )
                    ],
                )
            points.append((float(point[0]), float(point[1])))
        segment.points = points
        new_length = polyline_length(points)
        new_layout, _ = route_layout(updated)
        clipped_triggers = [
            trigger.id
            for trigger in updated.triggers
            if trigger.local_mileage_m
            > new_layout[trigger.segment_id]["length"] + TOL
        ]
        clipped_zones = [
            zone.id
            for zone in updated.response_zones
            if zone.local_anchor_mileage_m
            > new_layout[zone.segment_id]["length"] + TOL
        ]
        if clipped_triggers or clipped_zones:
            return RevisionOutcome(
                None,
                revision,
                [
                    _error(
                        "E042_REVISION_CLIPPED",
                        "路线修订裁掉了依赖触发点或响应区，未执行静默裁剪",
                        "changes",
                        {
                            "clipped_trigger_ids": sorted(clipped_triggers),
                            "clipped_zone_ids": sorted(clipped_zones),
                            "old_segment_length_m": r6(old_length),
                            "new_segment_length_m": r6(new_length),
                        },
                    )
                ],
            )
        for trigger in updated.triggers:
            trigger.at_mileage_m = (
                new_layout[trigger.segment_id]["start"] + trigger.local_mileage_m
            )
        _resize_audience_slices(updated)
        summary.update(
            {
                "old_segment_length_m": r6(old_length),
                "new_segment_length_m": r6(new_length),
                "length_delta_m": r6(new_length - old_length),
                "downstream_global_mileage_shift_m": r6(
                    new_layout[target]["end"] - old_layout[target]["end"]
                ),
            }
        )

    elif kind == "device_update":
        device = device_by_id.get(target)
        if device is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E040_REVISION_TARGET_MISSING", f"设备 {target} 不存在", "target")],
            )
        changes = _require_changes(revision)
        if changes is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E043_REVISION_INVALID", "device_update 缺少 changes", "changes")],
            )
        allowed = {
            "max_audio_channels",
            "max_light_fixtures",
            "max_response_latency_frames",
        }
        unknown = sorted(set(changes) - allowed)
        if unknown:
            return RevisionOutcome(
                None,
                revision,
                [
                    _error(
                        "E047_REVISION_CHANGE_UNKNOWN",
                        "设备修订包含未声明字段",
                        "changes",
                        {"unknown_fields": unknown},
                    )
                ],
            )
        for field_name, value in changes.items():
            if not isinstance(value, int) or value < 0:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E043_REVISION_INVALID",
                            f"{field_name} 必须是非负整数",
                            f"changes.{field_name}",
                        )
                    ],
                )
            setattr(device, field_name, value)
        summary["changed_fields"] = sorted(changes)

    elif kind == "conflict_update":
        conflict = conflict_by_id.get(target)
        if conflict is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E040_REVISION_TARGET_MISSING", f"冲突声明 {target} 不存在", "target")],
            )
        changes = _require_changes(revision)
        if changes is None:
            return RevisionOutcome(
                None,
                revision,
                [_error("E043_REVISION_INVALID", "conflict_update 缺少 changes", "changes")],
            )
        allowed = {"policy", "winner_trigger_id", "key"}
        unknown = sorted(set(changes) - allowed)
        if unknown:
            return RevisionOutcome(
                None,
                revision,
                [
                    _error(
                        "E047_REVISION_CHANGE_UNKNOWN",
                        "冲突修订包含未声明字段",
                        "changes",
                        {"unknown_fields": unknown},
                    )
                ],
            )
        for field_name, value in changes.items():
            setattr(conflict, field_name, value)
        summary["changed_fields"] = sorted(changes)

    elif kind in {"route_segment_remove", "trigger_remove"}:
        if kind == "route_segment_remove":
            dependent_triggers = sorted(
                trigger.id
                for trigger in updated.triggers
                if trigger.segment_id == target
            )
            dependent_zones = sorted(
                zone.id for zone in updated.response_zones if zone.segment_id == target
            )
            if dependent_triggers or dependent_zones:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E042_REVISION_CLIPPED",
                            "删除巡游段会裁掉依赖触发点或响应区，已拒绝",
                            "target",
                            {
                                "segment_id": target,
                                "dependent_trigger_ids": dependent_triggers,
                                "dependent_zone_ids": dependent_zones,
                            },
                        )
                    ],
                )
            old_count = len(updated.route_segments)
            updated.route_segments = [
                segment for segment in updated.route_segments if segment.id != target
            ]
            if len(updated.route_segments) == old_count:
                return RevisionOutcome(
                    None,
                    revision,
                    [_error("E040_REVISION_TARGET_MISSING", f"巡游段 {target} 不存在", "target")],
                )
        else:
            trigger = trigger_by_id.get(target)
            if trigger is None:
                return RevisionOutcome(
                    None,
                    revision,
                    [_error("E040_REVISION_TARGET_MISSING", f"触发点 {target} 不存在", "target")],
                )
            dependent_conflicts = sorted(
                conflict.id
                for conflict in updated.conflicts
                if target in conflict.trigger_ids
            )
            dependent_scenes = sorted(
                scene.id for scene in updated.lighting_scenes if scene.trigger_id == target
            )
            if dependent_conflicts or dependent_scenes:
                return RevisionOutcome(
                    None,
                    revision,
                    [
                        _error(
                            "E042_REVISION_CLIPPED",
                            "删除触发点会裁掉依赖冲突或灯光场景，已拒绝",
                            "target",
                            {
                                "trigger_id": target,
                                "dependent_conflict_ids": dependent_conflicts,
                                "dependent_scene_ids": dependent_scenes,
                            },
                        )
                    ],
                )
            updated.triggers = [
                item for item in updated.triggers if item.id != target
            ]
        _resize_audience_slices(updated)
        summary["removed"] = target

    else:
        return RevisionOutcome(
            None,
            revision,
            [
                _error(
                    "E046_REVISION_KIND_UNKNOWN",
                    f"未知的局部修订类型: {kind}",
                    "kind",
                )
            ],
        )

    updated.fingerprint = compute_project_fingerprint(updated)
    validation_errors = validate_project(updated)
    if validation_errors:
        # Attach dependency context so a missing declaration is not mistaken
        # for a generic validation failure.
        return RevisionOutcome(
            None,
            revision,
            validation_errors,
            summary,
        )
    summary["old_fingerprint"] = old_fingerprint
    summary["new_fingerprint"] = updated.fingerprint
    return RevisionOutcome(updated, revision, [], summary)


def determine_impact(
    old_project: ParadeProject,
    new_project: ParadeProject,
    revision: dict[str, Any],
    change_summary: dict[str, Any],
) -> ImpactClosure:
    closure = ImpactClosure()
    kind = revision.get("kind")
    target = revision.get("target")
    old_layout, _ = route_layout(old_project)
    new_layout, _ = route_layout(new_project)
    old_triggers = {trigger.id: trigger for trigger in old_project.triggers}
    new_triggers = {trigger.id: trigger for trigger in new_project.triggers}
    all_triggers = {**old_triggers, **new_triggers}
    old_zones = {zone.id: zone for zone in old_project.response_zones}
    new_zones = {zone.id: zone for zone in new_project.response_zones}
    all_zones = {**old_zones, **new_zones}
    all_scenes = {
        scene.id: scene
        for scene in old_project.lighting_scenes + new_project.lighting_scenes
    }
    all_devices = {
        device.id: device
        for device in old_project.devices + new_project.devices
    }
    all_conflicts = {
        conflict.id: conflict
        for conflict in old_project.conflicts + new_project.conflicts
    }

    if kind == "trigger_update":
        if isinstance(target, str):
            closure.triggers.add(target)
        for conflict in all_conflicts.values():
            if target in conflict.trigger_ids:
                closure.conflicts.add(conflict.id)
                closure.triggers.update(conflict.trigger_ids)
    elif kind == "trigger_remove":
        # Include the removed trigger's former dependencies even though the
        # revision is rejected when they exist; useful for diagnostics.
        if isinstance(target, str):
            closure.triggers.add(target)
    elif kind == "device_update":
        if isinstance(target, str):
            closure.devices.add(target)
        for trigger in all_triggers.values():
            if trigger.device_id == target:
                closure.triggers.add(trigger.id)
    elif kind == "conflict_update":
        conflict = all_conflicts.get(target)
        if conflict:
            closure.conflicts.add(conflict.id)
            closure.triggers.update(conflict.trigger_ids)
    elif kind in {"route_update", "route_segment_remove"}:
        if isinstance(target, str) and target in old_layout:
            closure.segments.add(target)
            segment_index = next(
                (
                    index
                    for index, segment in enumerate(old_project.route_segments)
                    if segment.id == target
                ),
                len(old_project.route_segments),
            )
            old_length = old_layout[target]["length"]
            new_length = (
                new_layout[target]["length"]
                if target in new_layout
                else 0.0
            )
            if abs(old_length - new_length) > TOL or target not in new_layout:
                for segment in old_project.route_segments[segment_index:]:
                    closure.segments.add(segment.id)
            for trigger in all_triggers.values():
                if trigger.segment_id in closure.segments:
                    closure.triggers.add(trigger.id)
            for zone in all_zones.values():
                if zone.segment_id in closure.segments:
                    closure.zones.add(zone.id)

    for trigger in all_triggers.values():
        if trigger.segment_id not in closure.segments and trigger.id in closure.triggers:
            closure.segments.add(trigger.segment_id)
    for zone in all_zones.values():
        if zone.id in closure.zones:
            closure.segments.add(zone.segment_id)
    for conflict in all_conflicts.values():
        if conflict.id in closure.conflicts:
            closure.triggers.update(conflict.trigger_ids)

    # Device -> trigger is a true invalidation edge only when the device
    # capability itself changes. A trigger priority edit must not fan out to
    # every unrelated event that happens to share the same device.
    expand_device_to_triggers = kind == "device_update"
    changed = True
    while changed:
        before = (
            len(closure.segments),
            len(closure.triggers),
            len(closure.devices),
            len(closure.scenes),
            len(closure.zones),
            len(closure.conflicts),
        )
        for trigger in all_triggers.values():
            if trigger.id not in closure.triggers:
                continue
            closure.segments.add(trigger.segment_id)
            closure.devices.add(trigger.device_id)
            if trigger.lighting_scene_id:
                closure.scenes.add(trigger.lighting_scene_id)
            if trigger.response_zone_id:
                closure.zones.add(trigger.response_zone_id)
        for device in all_devices.values():
            if (
                device.id in closure.devices
                and expand_device_to_triggers
                and device.id == target
            ):
                for trigger in all_triggers.values():
                    if trigger.device_id == device.id:
                        closure.triggers.add(trigger.id)
        for zone in all_zones.values():
            if zone.id in closure.zones:
                closure.segments.add(zone.segment_id)
        for conflict in all_conflicts.values():
            if conflict.id in closure.conflicts:
                closure.triggers.update(conflict.trigger_ids)
            elif any(trigger_id in closure.triggers for trigger_id in conflict.trigger_ids):
                closure.conflicts.add(conflict.id)
                closure.triggers.update(conflict.trigger_ids)
        after = (
            len(closure.segments),
            len(closure.triggers),
            len(closure.devices),
            len(closure.scenes),
            len(closure.zones),
            len(closure.conflicts),
        )
        changed = before != after

    closure.devices = {
        trigger.device_id
        for trigger in all_triggers.values()
        if trigger.id in closure.triggers
    } | {device_id for device_id in closure.devices if device_id in all_devices}
    return closure


def _dirty_cache_sets(
    old_project: ParadeProject,
    new_project: ParadeProject,
    revision: dict[str, Any],
    change_summary: dict[str, Any],
    impact: ImpactClosure,
) -> tuple[set[str], set[str]]:
    """Return only entities whose cached occurrence/geometry must be rebuilt."""
    kind = revision.get("kind")
    target = revision.get("target")
    dirty_triggers: set[str] = set()
    dirty_scenes: set[str] = set()
    old_triggers = {trigger.id: trigger for trigger in old_project.triggers}
    new_triggers = {trigger.id: trigger for trigger in new_project.triggers}
    old_scenes = {scene.id: scene for scene in old_project.lighting_scenes}
    new_scenes = {scene.id: scene for scene in new_project.lighting_scenes}

    if kind == "trigger_update":
        if isinstance(target, str) and target in new_triggers:
            dirty_triggers.add(target)
            old_trigger = old_triggers.get(target)
            new_trigger = new_triggers[target]
            if old_trigger is None or (
                abs(old_trigger.at_mileage_m - new_trigger.at_mileage_m) > TOL
                or old_trigger.segment_id != new_trigger.segment_id
            ):
                for scene in new_scenes.values():
                    if scene.trigger_id == target:
                        dirty_scenes.add(scene.id)
    elif kind == "route_update":
        if isinstance(target, str):
            old_layout, _ = route_layout(old_project)
            new_layout, _ = route_layout(new_project)
            for trigger in new_triggers.values():
                old_trigger = old_triggers.get(trigger.id)
                if old_trigger is None or (
                    abs(old_trigger.at_mileage_m - trigger.at_mileage_m) > TOL
                ):
                    dirty_triggers.add(trigger.id)
            for scene in new_scenes.values():
                trigger = new_triggers.get(scene.trigger_id)
                old_scene = old_scenes.get(scene.id)
                if (
                    trigger is not None
                    and trigger.segment_id == target
                    and (
                        old_scene is None
                        or old_scene.trigger_id != scene.trigger_id
                        or old_scene.response_zone_id != scene.response_zone_id
                        or abs(
                            old_layout.get(target, {}).get("length", 0.0)
                            - new_layout.get(target, {}).get("length", 0.0)
                        )
                        > TOL
                    )
                ):
                    dirty_scenes.add(scene.id)
    return dirty_triggers, dirty_scenes


def _frame_indexes_for_impact(
    project: ParadeProject,
    compiled: CompiledProject,
    impact: ImpactClosure,
) -> list[int]:
    indexes: set[int] = set()
    for frame in compiled.frames:
        if frame["segment_id"] in impact.segments:
            indexes.add(frame["frame"])
            continue
        event_source_ids = {
            event["source_trigger_id"]
            for key in (
                "candidate_events",
                "effective_events",
                "suppressed_events",
            )
            for event in frame[key]
        }
        if event_source_ids & impact.triggers:
            indexes.add(frame["frame"])
    return sorted(indexes)


def _ranges(indexes: Iterable[int]) -> list[dict[str, int]]:
    values = sorted(set(indexes))
    if not values:
        return []
    ranges = []
    start = values[0]
    previous = values[0]
    for value in values[1:]:
        if value == previous + 1:
            previous = value
            continue
        ranges.append({"start_frame": start, "end_frame": previous})
        start = value
        previous = value
    ranges.append({"start_frame": start, "end_frame": previous})
    return ranges


def evaluate_revision(
    project: ParadeProject,
    revision: dict[str, Any],
    *,
    baseline: CompiledProject | None = None,
) -> dict[str, Any]:
    baseline = baseline or compile_project(project)
    outcome = apply_revision(project, revision)
    revision_id = revision.get("id") if isinstance(revision, dict) else None
    if outcome.errors or outcome.project is None:
        return {
            "id": revision_id,
            "revision": revision,
            "status": "rejected",
            "business_errors": [error.to_dict() for error in outcome.errors],
            "change_summary": outcome.change_summary,
        }
    new_project = outcome.project
    impact = determine_impact(project, new_project, revision, outcome.change_summary)
    dirty_triggers, dirty_scenes = _dirty_cache_sets(
        project,
        new_project,
        revision,
        outcome.change_summary,
        impact,
    )
    incremental = compile_project(
        new_project,
        baseline=baseline,
        affected_trigger_ids=dirty_triggers,
        affected_scene_ids=dirty_scenes,
    )
    full = compile_project(new_project)
    segment_ids = {segment.id for segment in new_project.route_segments}
    comparison = compare_frame_results(
        incremental.frames,
        full.frames,
        segment_ids=segment_ids,
    )
    baseline_by_frame = {frame["frame"]: frame for frame in baseline.frames}
    incremental_by_frame = {frame["frame"]: frame for frame in incremental.frames}
    changed_indexes = [
        index
        for index in sorted(set(baseline_by_frame) | set(incremental_by_frame))
        if index not in baseline_by_frame
        or index not in incremental_by_frame
        or canonical_json(baseline_by_frame[index])
        != canonical_json(incremental_by_frame[index])
    ]
    affected_indexes = sorted(
        set(_frame_indexes_for_impact(new_project, incremental, impact))
        | set(changed_indexes)
    )
    selected_frames = [
        incremental_by_frame[index]
        for index in affected_indexes
        if index in incremental_by_frame
    ]
    full_summary = build_report(full)["summary"] if full.frames else {}
    return {
        "id": revision_id,
        "revision": revision,
        "status": "applied",
        "business_errors": [],
        "change_summary": outcome.change_summary,
        "project_fingerprint": new_project.fingerprint,
        "affected": {
            **impact.to_dict(),
            "frame_ranges": _ranges(affected_indexes),
            "frame_count": len(affected_indexes),
        },
        "recomputation": {
            "cache_dirty_trigger_ids": sorted(dirty_triggers),
            "cache_dirty_scene_ids": sorted(dirty_scenes),
            "recomputed_trigger_ids": incremental.recomputed_trigger_ids,
            "reused_trigger_ids": incremental.reused_trigger_ids,
            "recomputed_scene_ids": incremental.recomputed_scene_ids,
            "reused_scene_ids": incremental.reused_scene_ids,
            "affected_frame_count": len(affected_indexes),
            "changed_frame_count": len(changed_indexes),
            "changed_frame_ranges": _ranges(changed_indexes),
        },
        "incremental_result": {
            "frames": selected_frames,
            "affected_frame_sha256": frame_result_sha256(selected_frames),
            "all_frames_sha256": frame_result_sha256(incremental.frames),
            "empty_candidate_frames": [
                frame["frame"]
                for frame in selected_frames
                if not frame["candidate_events"]
            ],
            "adjudications": incremental.resolution.adjudications,
            "interaction_segments": incremental.interaction_segments,
            "summary": {
                "selected_frame_count": len(selected_frames),
                "changed_frame_count": len(changed_indexes),
            },
        },
        "full_recompute": {
            "frame_count": len(full.frames),
            "all_frames_sha256": frame_result_sha256(full.frames),
            "summary": full_summary,
        },
        "comparison": comparison,
    }


def evaluate_demo_revisions(
    project: ParadeProject,
    baseline: CompiledProject | None = None,
) -> list[dict[str, Any]]:
    baseline = baseline or compile_project(project)
    revisions: list[dict[str, Any]] = [
        {
            "id": "rev-trigger-priority",
            "kind": "trigger_update",
            "target": "trg-04-announce",
            "changes": {"priority": 1},
            "label": "降低林荫大道播报优先级，让挥手互动重新生效",
        },
        {
            "id": "rev-route-detour",
            "kind": "route_update",
            "target": "seg-01",
            "changes": {
                "point_index": 1,
                "point": [project.route_segments[0].points[1][0], 5.0],
            },
            "label": "林荫大道第二折点外扩，路线长度与下游边界整体变化",
        },
        {
            "id": "rev-device-audio",
            "kind": "device_update",
            "target": "dev-audio",
            "changes": {"max_audio_channels": 2},
            "label": "临时降低主扩声音频通道能力以验证设备超限重算",
        },
    ]
    results = [
        evaluate_revision(project, revision, baseline=baseline)
        for revision in revisions
    ]
    rejected = [
        {
            "id": "rev-rejected-clipped",
            "revision": {
                "id": "rev-rejected-clipped",
                "kind": "route_segment_remove",
                "target": "seg-03",
            },
            "label": "试图删除仍有触发点依赖的巡游段",
        },
        {
            "id": "rev-rejected-missing-dependency",
            "revision": {
                "id": "rev-rejected-missing-dependency",
                "kind": "trigger_update",
                "target": "trg-01-music",
                "changes": {"device_id": "dev-does-not-exist"},
            },
            "label": "修订声明的设备依赖不存在",
        },
    ]
    rejected_results = []
    for item in rejected:
        result = evaluate_revision(project, item["revision"], baseline=baseline)
        rejected_results.append({**item, **result})
    return results + rejected_results


def error_catalog() -> dict[str, str]:
    return {
        "E001_SCHEMA_UNSUPPORTED": "工程 schema 版本不受支持",
        "E002_ROUTE_EMPTY": "路线没有巡游段",
        "E003_INVALID_SPEED": "逐帧速度非法",
        "E004_EMPTY_ID": "实体缺少稳定 ID",
        "E005_DUPLICATE_ID": "实体 ID 重复",
        "E006_SEGMENT_TOO_SHORT": "巡游段折线点不足",
        "E007_INVALID_POINT": "折线点坐标非法",
        "E008_ZERO_LENGTH_SEGMENT": "巡游段长度为 0",
        "E009_INVALID_DEVICE_CAPACITY": "设备能力上限非法",
        "E010_TRIGGER_UNKNOWN_SEGMENT": "触发点引用了不存在的巡游段",
        "E011_TRIGGER_OUTSIDE_SEGMENT": "触发点段内里程越界",
        "E012_TRIGGER_MILEAGE_MISMATCH": "触发点全局/段内里程不一致",
        "E013_UNKNOWN_TRIGGER_TYPE": "未知触发类型",
        "E014_EVENT_KIND_MISMATCH": "触发类型与事件类型不匹配",
        "E015_INVALID_TRIGGER_WINDOW": "触发命中窗口为负",
        "E016_INVALID_EVENT_TIMING": "事件延迟或持续时间非法",
        "E017_INVALID_RESOURCE_DEMAND": "音频通道或灯组需求为负",
        "E018_TRIGGER_UNKNOWN_DEVICE": "触发点引用了不存在的设备",
        "E019_TRIGGER_UNKNOWN_SCENE": "触发点引用了不存在的灯光场景",
        "E020_TRIGGER_UNKNOWN_ZONE": "触发点引用了不存在的响应区",
        "E021_DEVICE_KIND_MISMATCH": "设备能力类型与事件需求不匹配",
        "E022_ZONE_UNKNOWN_SEGMENT": "响应区引用了不存在的巡游段",
        "E023_ZONE_OUTSIDE_SEGMENT": "响应区锚点超出巡游段",
        "E024_INVALID_ZONE_SIZE": "响应区尺寸非法",
        "E025_INVALID_PERCEPTION_RADIUS": "感知半径非法",
        "E026_INVALID_COVERAGE_THRESHOLD": "覆盖门槛非法",
        "E027_RESPONSE_ZONE_NOT_CONVEX": "响应区多边形不是凸多边形",
        "E028_SCENE_UNKNOWN_TRIGGER": "灯光场景引用了不存在的触发点",
        "E029_SCENE_UNKNOWN_ZONE": "灯光场景引用了不存在的响应区",
        "E030_SCENE_FIXTURE_RANGE": "灯光场景灯组数量越界",
        "E031_SCENE_BEAM_ANGLE": "灯光投射角非法",
        "E032_SCENE_HEIGHT": "灯组安装高度非法",
        "E033_SCENE_SPACING": "灯组间距非法",
        "E034_CONFLICT_PAIR_INVALID": "冲突声明触发点对非法",
        "E035_CONFLICT_MISSING_DEPENDENCY": "冲突声明缺少触发点依赖",
        "E036_CONFLICT_POLICY": "冲突策略非法",
        "E037_CONFLICT_WINNER_MISSING": "显式冲突胜者缺失",
        "E038_CONFLICT_PRIORITY_TIE": "优先级裁决遇到同优先级平局",
        "E039_CONFLICT_KEY_MISSING": "冲突声明键缺失",
        "E040_REVISION_TARGET_MISSING": "修订目标不存在",
        "E041_REVISION_DEPENDENCY_MISSING": "修订缺少依赖声明或依赖不存在",
        "E042_REVISION_CLIPPED": "局部修订会裁掉依赖实体，已拒绝",
        "E043_REVISION_INVALID": "修订结构或字段值非法",
        "E045_CONFLICT_CYCLE": "并发冲突声明成环",
        "E046_REVISION_KIND_UNKNOWN": "未知修订类型",
        "E047_REVISION_CHANGE_UNKNOWN": "修订包含未声明字段",
        "E048_REQUIRED_DEPENDENCY_MISSING": "业务实体缺少必需依赖声明",
        "E049_SCENE_CAPACITY_EXCEEDED": "事件灯组需求超过场景灯组数量",
        "E050_AUDIENCE_SLICES_EMPTY": "观众密度时间片为空",
        "E051_AUDIENCE_SLICE_GAP": "观众密度时间片不连续",
        "E052_AUDIENCE_SLICE_RANGE": "观众密度时间片帧区间非法",
        "E053_AUDIENCE_LEVEL": "未知观众密度等级",
        "E054_AUDIENCE_SLICE_COVERAGE": "观众密度时间片未完整覆盖",
        "E055_GEOMETRY_COMPILE_FAILED": "路线或投射几何无法完成编译",
    }
