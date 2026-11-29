"""Frame compiler for routes, triggered events, lighting, and devices."""

from __future__ import annotations

import copy
import hashlib
import heapq
import json
import math
from collections import defaultdict
from typing import Any, Iterable

from .generator import project_frame_count, route_layout
from .geometry import (
    average_point,
    distance,
    left_normal,
    point_at_polyline_distance,
    polygon_area,
    polygon_centroid,
    rectangle_from_local_frame,
    regular_polygon,
    union_intersection_area,
)
from .models import (
    CAUSE_ORDER,
    DENSITY_COVERAGE_FACTORS,
    BusinessError,
    CompiledProject,
    EventOccurrence,
    ParadeProject,
    Resolution,
    RouteFrameState,
    SceneMetrics,
    TriggerPoint,
)
from .utils import (
    canonical_json,
    clamp,
    point_dict,
    project_to_dict,
    r6,
)
from .validation import TOL, validate_project


FRAME_BOUNDARY_TOL = 1e-7
COVERAGE_EPS = 1e-8


def _route_frame_states(project: ParadeProject) -> list[RouteFrameState]:
    layout, total = route_layout(project)
    segment_ids = [segment.id for segment in project.route_segments]
    frame_count = project_frame_count(project)
    audience_lookup = _audience_lookup(project)
    states: list[RouteFrameState] = []

    for frame in range(frame_count):
        requested = frame * project.speed_m_per_frame
        overshot = requested > total + FRAME_BOUNDARY_TOL
        mileage = min(requested, total)
        warnings: list[dict[str, Any]] = []
        selected_index = len(segment_ids) - 1

        for index, segment_id in enumerate(segment_ids):
            segment_layout = layout[segment_id]
            start = segment_layout["start"]
            end = segment_layout["end"]
            if index == len(segment_ids) - 1:
                if mileage >= start - FRAME_BOUNDARY_TOL:
                    selected_index = index
                break
            if mileage < end - FRAME_BOUNDARY_TOL:
                selected_index = index
                break
            if abs(mileage - end) <= FRAME_BOUNDARY_TOL:
                selected_index = index + 1
                warnings.append(
                    {
                        "code": "W_SEGMENT_BOUNDARY_OVERLAP",
                        "message": "里程落在相邻巡游段边界，采用左闭右开规则归入后一段",
                        "frame": frame,
                        "mileage_m": r6(mileage),
                        "candidate_segment_ids": [
                            segment_id,
                            segment_ids[index + 1],
                        ],
                        "selected_segment_id": segment_ids[index + 1],
                        "selection_rule": "[start_m, end_m) 内部边界归后一段",
                    }
                )
                break

        selected_id = segment_ids[selected_index]
        selected_layout = layout[selected_id]
        local_mileage = clamp(
            mileage - selected_layout["start"],
            0.0,
            selected_layout["length"],
        )
        segment = project.route_segments[selected_index]
        position, _, _ = point_at_polyline_distance(segment.points, local_mileage)

        if overshot:
            warnings.append(
                {
                    "code": "W_ROUTE_OVERSHOOT",
                    "message": "整数帧请求里程越过路线总长，逐帧里程截断到总长",
                    "frame": frame,
                    "requested_mileage_m": r6(requested),
                    "effective_mileage_m": r6(mileage),
                    "route_total_length_m": r6(total),
                    "selected_segment_id": selected_id,
                }
            )
        elif abs(requested - total) <= FRAME_BOUNDARY_TOL:
            warnings.append(
                {
                    "code": "W_ROUTE_END_BOUNDARY",
                    "message": "里程恰好落在路线终点，采用最后一段右端闭合规则",
                    "frame": frame,
                    "mileage_m": r6(mileage),
                    "selected_segment_id": selected_id,
                    "selection_rule": "末段使用 [start_m, end_m]",
                }
            )

        states.append(
            RouteFrameState(
                frame=frame,
                requested_mileage_m=requested,
                mileage_m=mileage,
                position=position,
                segment_id=selected_id,
                segment_index=selected_index,
                segment_local_mileage_m=local_mileage,
                warnings=warnings,
                audience=_audience_for_frame(audience_lookup, frame),
            )
        )
    return states


def _audience_lookup(project: ParadeProject) -> list[Any]:
    return sorted(project.audience_slices, key=lambda item: item.start_frame)


def _audience_for_frame(audience: list[Any], frame: int) -> Any:
    for item in audience:
        if item.start_frame <= frame < item.end_frame:
            return item
    if not audience:
        raise ValueError("audience slice sequence is empty")
    return audience[-1]


def _trigger_signature(trigger: TriggerPoint, speed: float) -> tuple[Any, ...]:
    return (
        trigger.segment_id,
        r6(trigger.at_mileage_m),
        r6(trigger.local_mileage_m),
        r6(trigger.window_before_m),
        r6(trigger.window_after_m),
        trigger.trigger_type,
        trigger.event_kind,
        trigger.priority,
        trigger.delay_frames,
        trigger.duration_frames,
        trigger.device_id,
        trigger.audio_channels,
        trigger.light_fixtures,
        trigger.lighting_scene_id,
        trigger.response_zone_id,
        r6(speed),
    )


def _trigger_fire_frame(
    trigger: TriggerPoint,
    route_frames: list[RouteFrameState],
) -> int | None:
    window_start = trigger.at_mileage_m - trigger.window_before_m
    window_end = trigger.at_mileage_m + trigger.window_after_m
    previous_mileage: float | None = None
    for state in route_frames:
        mileage = state.mileage_m
        if mileage >= window_start - TOL and mileage <= window_end + TOL:
            return state.frame
        if (
            previous_mileage is not None
            and previous_mileage < window_start - TOL
            and mileage > window_end + TOL
        ):
            return None
        previous_mileage = mileage
    return None


def _occurrence_for_trigger(
    trigger: TriggerPoint,
    route_frames: list[RouteFrameState],
    frame_count: int,
) -> tuple[EventOccurrence | None, dict[str, Any] | None]:
    fire_frame = _trigger_fire_frame(trigger, route_frames)
    if fire_frame is None:
        return (
            None,
            {
                "code": "W_TRIGGER_WINDOW_MISSED",
                "message": "整数帧步进跨越了触发点命中窗口，未生成候选事件",
                "trigger_id": trigger.id,
                "window_m": [
                    r6(trigger.at_mileage_m - trigger.window_before_m),
                    r6(trigger.at_mileage_m + trigger.window_after_m),
                ],
            },
        )
    effective_frame = fire_frame + trigger.delay_frames
    end_frame = effective_frame + trigger.duration_frames
    occurrence = EventOccurrence(
        event_id=f"{trigger.id}@{fire_frame:04d}",
        trigger_id=trigger.id,
        trigger_type=trigger.trigger_type,
        event_kind=trigger.event_kind,
        trigger_frame=fire_frame,
        trigger_mileage_m=trigger.at_mileage_m,
        effective_frame=effective_frame,
        end_frame=end_frame,
        priority=trigger.priority,
        device_id=trigger.device_id,
        audio_channels=trigger.audio_channels,
        light_fixtures=trigger.light_fixtures,
        lighting_scene_id=trigger.lighting_scene_id,
        response_zone_id=trigger.response_zone_id,
        label=trigger.label,
    )
    warning = None
    if effective_frame >= frame_count:
        warning = {
            "code": "W_EVENT_EFFECTIVE_AFTER_END",
            "message": "事件的生效帧落在路线结束之后",
            "trigger_id": trigger.id,
            "event_id": occurrence.event_id,
            "effective_frame": effective_frame,
            "last_route_frame": frame_count - 1,
        }
    return occurrence, warning


def _build_occurrences(
    project: ParadeProject,
    route_frames: list[RouteFrameState],
    baseline: CompiledProject | None = None,
    affected_trigger_ids: set[str] | None = None,
) -> tuple[list[EventOccurrence], list[str], list[str], list[dict[str, Any]]]:
    frame_count = len(route_frames)
    affected = (
        set(affected_trigger_ids)
        if affected_trigger_ids is not None
        else {trigger.id for trigger in project.triggers}
    )
    baseline_trigger_map = (
        {trigger.id: trigger for trigger in baseline.project.triggers} if baseline else {}
    )
    baseline_occurrences = (
        {occurrence.trigger_id: occurrence for occurrence in baseline.occurrences}
        if baseline
        else {}
    )
    baseline_warning_by_trigger: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if baseline:
        for warning in baseline.occurrence_warnings:
            trigger_id = warning.get("trigger_id")
            if trigger_id:
                baseline_warning_by_trigger[trigger_id].append(warning)

    occurrences: list[EventOccurrence] = []
    warnings: list[dict[str, Any]] = []
    recomputed: list[str] = []
    reused: list[str] = []
    for trigger in project.triggers:
        can_reuse = (
            baseline is not None
            and trigger.id not in affected
            and trigger.id in baseline_trigger_map
            and trigger.id in baseline_occurrences
            and _trigger_signature(baseline_trigger_map[trigger.id], baseline.project.speed_m_per_frame)
            == _trigger_signature(trigger, project.speed_m_per_frame)
        )
        if can_reuse:
            occurrences.append(copy.deepcopy(baseline_occurrences[trigger.id]))
            reused.append(trigger.id)
            warnings.extend(copy.deepcopy(baseline_warning_by_trigger.get(trigger.id, [])))
            continue
        recomputed.append(trigger.id)
        occurrence, warning = _occurrence_for_trigger(trigger, route_frames, frame_count)
        if occurrence is not None:
            occurrences.append(occurrence)
        if warning is not None:
            warnings.append(warning)
    warnings.sort(
        key=lambda item: (
            item.get("trigger_id", ""),
            item.get("event_id", ""),
            item.get("code", ""),
        )
    )
    return occurrences, recomputed, reused, warnings


def _conflict_map(project: ParadeProject) -> dict[frozenset[str], list[Any]]:
    result: dict[frozenset[str], list[Any]] = defaultdict(list)
    for conflict in project.conflicts:
        result[frozenset(conflict.trigger_ids)].append(conflict)
    return result


def _events_overlap(left: EventOccurrence, right: EventOccurrence) -> bool:
    return max(left.effective_frame, right.effective_frame) < min(left.end_frame, right.end_frame)


def _choose_winner(
    left: EventOccurrence,
    right: EventOccurrence,
    conflict: Any,
) -> tuple[EventOccurrence, EventOccurrence]:
    if conflict.policy == "explicit_winner":
        if conflict.winner_trigger_id == left.trigger_id:
            return left, right
        return right, left
    if left.priority >= right.priority:
        return left, right
    return right, left


def _resolve_events(
    project: ParadeProject,
    occurrences: list[EventOccurrence],
    frame_count: int,
) -> Resolution:
    events = sorted(
        occurrences,
        key=lambda item: (
            item.effective_frame,
            item.trigger_frame,
            item.trigger_id,
            item.event_id,
        ),
    )
    for event in events:
        event.effective_frame_count = 0
        event.suppressed_frame_count = 0
        event.suppression_records = []
    by_id = {event.event_id: event for event in events}
    conflicts = _conflict_map(project)
    errors: list[BusinessError] = []
    adjudications: list[dict[str, Any]] = []
    effective_by_frame: dict[int, list[EventOccurrence]] = {}
    suppressed_by_frame: dict[int, list[EventOccurrence]] = {}
    cycle_reported = False

    for frame in range(frame_count):
        active = [
            event
            for event in events
            if event.effective_frame <= frame < event.end_frame
        ]
        if not active:
            continue
        outgoing: dict[str, set[str]] = defaultdict(set)
        incoming: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        for left_index in range(len(active)):
            left = active[left_index]
            for right_index in range(left_index + 1, len(active)):
                right = active[right_index]
                declarations = conflicts.get(
                    frozenset((left.trigger_id, right.trigger_id)),
                    [],
                )
                if not declarations or not _events_overlap(left, right):
                    continue
                for conflict in declarations:
                    winner, loser = _choose_winner(left, right, conflict)
                    if (
                        winner.priority == loser.priority
                        and conflict.policy == "higher_priority"
                    ):
                        errors.append(
                            BusinessError(
                                "E038_CONFLICT_PRIORITY_TIE",
                                "并发冲突双方的优先级相同，无法按优先级裁决",
                                f"conflicts[{conflict.id}]",
                                {
                                    "frame": frame,
                                    "conflict_key": conflict.key,
                                    "trigger_ids": [
                                        left.trigger_id,
                                        right.trigger_id,
                                    ],
                                    "priority": winner.priority,
                                },
                            )
                        )
                        continue
                    outgoing[winner.event_id].add(loser.event_id)
                    incoming[loser.event_id][winner.event_id] = {
                        "conflict": conflict,
                        "winner": winner,
                        "loser": loser,
                    }

        indegree = {event.event_id: len(incoming[event.event_id]) for event in active}
        ready: list[tuple[tuple[Any, ...], str]] = []
        for event in active:
            if indegree[event.event_id] == 0:
                heapq.heappush(
                    ready,
                    (
                        (
                            event.effective_frame,
                            event.trigger_frame,
                            -event.priority,
                            event.trigger_id,
                            event.event_id,
                        ),
                        event.event_id,
                    ),
                )
        order: list[EventOccurrence] = []
        while ready:
            _, event_id = heapq.heappop(ready)
            event = by_id[event_id]
            order.append(event)
            for successor_id in sorted(outgoing[event_id]):
                indegree[successor_id] -= 1
                if indegree[successor_id] == 0:
                    successor = by_id[successor_id]
                    heapq.heappush(
                        ready,
                        (
                            (
                                successor.effective_frame,
                                successor.trigger_frame,
                                -successor.priority,
                                successor.trigger_id,
                                successor.event_id,
                            ),
                            successor.event_id,
                        ),
                    )
        if len(order) != len(active) and not cycle_reported:
            cyclic = sorted(
                event_id for event_id, value in indegree.items() if value > 0
            )
            errors.append(
                BusinessError(
                    "E045_CONFLICT_CYCLE",
                    "并发冲突声明形成环，无法生成确定性裁决",
                    "conflicts",
                    {"frame": frame, "event_ids": cyclic},
                )
            )
            cycle_reported = True

        accepted_ids: set[str] = set()
        for event in order:
            active_incoming = [
                incoming[event.event_id][winner_id]
                for winner_id in sorted(incoming[event.event_id])
                if winner_id in accepted_ids
            ]
            if not active_incoming:
                event.effective_frame_count += 1
                accepted_ids.add(event.event_id)
                continue
            event.suppressed_frame_count += 1
            for item in active_incoming:
                conflict = item["conflict"]
                winner = item["winner"]
                if conflict.policy == "explicit_winner":
                    basis_kind = "conflict_declaration"
                    rule = (
                        f"冲突声明 {conflict.key} 显式指定 "
                        f"{conflict.winner_trigger_id} 获胜"
                    )
                else:
                    basis_kind = "priority_compare"
                    rule = (
                        f"冲突声明 {conflict.key} 下比较优先级 "
                        f"{winner.priority} > {event.priority}"
                    )
                record = {
                    "basis_kind": basis_kind,
                    "conflict_id": conflict.id,
                    "conflict_key": conflict.key,
                    "policy": conflict.policy,
                    "decision_rule": rule,
                    "winner_event_id": winner.event_id,
                    "winner_trigger_id": winner.trigger_id,
                    "winner_priority": winner.priority,
                    "loser_event_id": event.event_id,
                    "loser_trigger_id": event.trigger_id,
                    "loser_priority": event.priority,
                    "overlap_frame_range": [frame, frame],
                    "decision_frame": frame,
                }
                event.suppression_records.append(record)
                adjudications.append(record)
        effective_by_frame[frame] = sorted(
            [event for event in active if event.event_id in accepted_ids],
            key=lambda item: (item.effective_frame, item.event_id),
        )
        suppressed_by_frame[frame] = sorted(
            [event for event in active if event.event_id not in accepted_ids],
            key=lambda item: (item.effective_frame, item.event_id),
        )

    accepted = [event for event in events if event.effective_frame_count > 0]
    suppressed = [event for event in events if event.suppressed_frame_count > 0]
    accepted.sort(key=lambda item: (item.effective_frame, item.event_id))
    suppressed.sort(key=lambda item: (item.effective_frame, item.event_id))
    adjudications.sort(
        key=lambda item: (
            item["decision_frame"],
            item["loser_trigger_id"],
            item["winner_trigger_id"],
            item["conflict_key"],
        )
    )
    return Resolution(
        accepted=accepted,
        suppressed=suppressed,
        adjudications=adjudications,
        effective_by_frame=effective_by_frame,
        suppressed_by_frame=suppressed_by_frame,
        errors=errors,
    )


def _route_point(
    project: ParadeProject,
    layout: dict[str, dict[str, float]],
    mileage: float,
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    clamped = clamp(mileage, 0.0, max(layout[segment_id]["end"] for segment_id in layout))
    for segment in project.route_segments:
        values = layout[segment.id]
        if clamped <= values["end"] + TOL and (
            clamped < values["end"] - TOL or segment is project.route_segments[-1]
        ):
            point, tangent, _ = point_at_polyline_distance(
                segment.points,
                clamped - values["start"],
            )
            return point, tangent, left_normal(tangent)
        if clamped < values["end"] - TOL:
            break
    segment = project.route_segments[-1]
    values = layout[segment.id]
    point, tangent, _ = point_at_polyline_distance(segment.points, values["length"])
    return point, tangent, left_normal(tangent)


def _zone_geometry(
    project: ParadeProject,
    layout: dict[str, dict[str, float]],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for zone in project.response_zones:
        segment_layout = layout[zone.segment_id]
        anchor_mileage = segment_layout["start"] + zone.local_anchor_mileage_m
        anchor, tangent, normal = _route_point(project, layout, anchor_mileage)
        center = (
            anchor[0]
            + tangent[0] * zone.center_along_offset_m
            + normal[0] * zone.center_lateral_offset_m,
            anchor[1]
            + tangent[1] * zone.center_along_offset_m
            + normal[1] * zone.center_lateral_offset_m,
        )
        polygon = rectangle_from_local_frame(
            center,
            tangent,
            normal,
            zone.half_length_m,
            zone.half_width_m,
        )
        result[zone.id] = {
            "zone": zone,
            "anchor_mileage_m": anchor_mileage,
            "anchor": anchor,
            "tangent": tangent,
            "normal": normal,
            "center": center,
            "polygon": polygon,
            "area_m2": polygon_area(polygon),
            "response_to_route_offset_m": math.hypot(
                zone.center_along_offset_m,
                zone.center_lateral_offset_m,
            ),
        }
    return result


def _lighting_scene_metrics(
    project: ParadeProject,
    layout: dict[str, dict[str, float]],
    zones: dict[str, dict[str, Any]],
) -> dict[str, SceneMetrics]:
    trigger_by_id = {trigger.id: trigger for trigger in project.triggers}
    metrics: dict[str, SceneMetrics] = {}
    for scene in project.lighting_scenes:
        trigger = trigger_by_id.get(scene.trigger_id)
        zone_data = zones.get(scene.response_zone_id)
        if trigger is None or zone_data is None:
            continue
        anchor, tangent, normal = _route_point(project, layout, trigger.at_mileage_m)
        half_span = (scene.fixture_count - 1) * scene.fixture_spacing_m / 2.0
        radius = scene.install_height_m * math.tan(
            math.radians(scene.beam_angle_deg) / 2.0
        )
        fixture_centers: list[tuple[float, float]] = []
        footprints: list[list[tuple[float, float]]] = []
        for index in range(scene.fixture_count):
            lateral = -half_span + index * scene.fixture_spacing_m
            center = (
                anchor[0]
                + tangent[0] * scene.along_offset_m
                + normal[0] * lateral,
                anchor[1]
                + tangent[1] * scene.along_offset_m
                + normal[1] * lateral,
            )
            fixture_centers.append(center)
            footprints.append(regular_polygon(center, radius, vertices=32))
        response_polygon = zone_data["polygon"]
        overlap_area = union_intersection_area(footprints, response_polygon)
        coverage_area = union_intersection_area(footprints)
        response_area = zone_data["area_m2"]
        coverage_ratio = clamp(
            overlap_area / response_area if response_area > TOL else 0.0,
            0.0,
            1.0,
        )
        coverage_centroid = average_point(fixture_centers)
        response_centroid = polygon_centroid(response_polygon)
        centroid_distance = distance(coverage_centroid, response_centroid)
        perception_radius = zone_data["zone"].perception_radius_m
        metrics[scene.id] = SceneMetrics(
            scene_id=scene.id,
            zone_id=scene.response_zone_id,
            fixture_centers=fixture_centers,
            fixture_footprints=footprints,
            coverage_polygon_count=len(footprints),
            coverage_area_m2=coverage_area,
            response_polygon=response_polygon,
            response_area_m2=response_area,
            overlap_area_m2=overlap_area,
            uncovered_area_m2=max(0.0, response_area - overlap_area),
            coverage_ratio=coverage_ratio,
            coverage_centroid=coverage_centroid,
            response_centroid=response_centroid,
            centroid_distance_m=centroid_distance,
            perception_radius_m=perception_radius,
            misalignment_m=max(0.0, centroid_distance - perception_radius),
            response_to_route_offset_m=zone_data["response_to_route_offset_m"],
            fully_uncovered=overlap_area <= COVERAGE_EPS,
        )
    return metrics


def _event_dict(event: EventOccurrence) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "source_trigger_id": event.trigger_id,
        "trigger_type": event.trigger_type,
        "event_kind": event.event_kind,
        "label": event.label,
        "trigger_frame": event.trigger_frame,
        "trigger_mileage_m": r6(event.trigger_mileage_m),
        "effective_frame": event.effective_frame,
        "active_to_frame_exclusive": event.end_frame,
        "delay_frames": event.delay_frames,
        "duration_frames": event.end_frame - event.effective_frame,
        "priority": event.priority,
        "device_id": event.device_id,
        "audio_channels": event.audio_channels,
        "light_fixtures": event.light_fixtures,
        "lighting_scene_id": event.lighting_scene_id,
        "response_zone_id": event.response_zone_id,
    }


def _candidate_dict(event: EventOccurrence) -> dict[str, Any]:
    payload = _event_dict(event)
    payload["source_trigger_id"] = event.trigger_id
    if event.suppressed_frame_count == 0:
        payload["final_status"] = (
            "effective" if event.effective_frame_count > 0 else "scheduled"
        )
    elif event.effective_frame_count == 0:
        payload["final_status"] = "suppressed"
    else:
        payload["final_status"] = "mixed"
    payload["effective_frame_count"] = event.effective_frame_count
    payload["suppressed_frame_count"] = event.suppressed_frame_count
    return payload


def _effective_event_dict(event: EventOccurrence) -> dict[str, Any]:
    payload = _event_dict(event)
    payload["resolution_status"] = "effective"
    payload["effective_frame_count"] = event.effective_frame_count
    payload["suppressed_frame_count"] = event.suppressed_frame_count
    return payload


def _suppressed_event_dict(event: EventOccurrence) -> dict[str, Any]:
    payload = _event_dict(event)
    payload["resolution_status"] = "suppressed"
    payload["effective_frame_count"] = event.effective_frame_count
    payload["suppressed_frame_count"] = event.suppressed_frame_count
    payload["suppressed_by"] = copy.deepcopy(event.suppression_records)
    return payload


def _scene_metric_dict(metric: SceneMetrics) -> dict[str, Any]:
    return {
        "scene_id": metric.scene_id,
        "response_zone_id": metric.zone_id,
        "coverage_polygon_count": metric.coverage_polygon_count,
        "coverage_area_m2": r6(metric.coverage_area_m2),
        "response_area_m2": r6(metric.response_area_m2),
        "overlap_area_m2": r6(metric.overlap_area_m2),
        "uncovered_area_m2": r6(metric.uncovered_area_m2),
        "coverage_ratio": r6(metric.coverage_ratio),
        "coverage_centroid": point_dict(metric.coverage_centroid),
        "response_centroid": point_dict(metric.response_centroid),
        "centroid_distance_m": r6(metric.centroid_distance_m),
        "perception_radius_m": r6(metric.perception_radius_m),
        "misalignment_m": r6(metric.misalignment_m),
        "response_to_route_offset_m": r6(metric.response_to_route_offset_m),
        "fully_uncovered": metric.fully_uncovered,
    }


def _device_limits(
    project: ParadeProject,
    active_events: list[EventOccurrence],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    devices = {device.id: device for device in project.devices}
    grouped: dict[str, list[EventOccurrence]] = defaultdict(list)
    for event in active_events:
        grouped[event.device_id].append(event)
    usages: list[dict[str, Any]] = []
    over_limit: list[dict[str, Any]] = []
    for device_id in sorted(grouped):
        device = devices.get(device_id)
        if device is None:
            continue
        events = grouped[device_id]
        audio = sum(event.audio_channels for event in events)
        fixtures = sum(event.light_fixtures for event in events)
        latencies = [
            {
                "event_id": event.event_id,
                "source_trigger_id": event.trigger_id,
                "trigger_frame": event.trigger_frame,
                "effective_frame": event.effective_frame,
                "delay_frames": event.delay_frames,
            }
            for event in events
        ]
        max_latency = max((item["delay_frames"] for item in latencies), default=0)
        audio_excess = max(0, audio - device.max_audio_channels)
        fixture_excess = max(0, fixtures - device.max_light_fixtures)
        latency_excess = max(0, max_latency - device.max_response_latency_frames)
        item = {
            "device_id": device_id,
            "device_label": device.label,
            "active_event_ids": sorted(event.event_id for event in events),
            "audio_channels_used": audio,
            "audio_channel_limit": device.max_audio_channels,
            "audio_channel_excess": audio_excess,
            "light_fixtures_used": fixtures,
            "light_fixture_limit": device.max_light_fixtures,
            "light_fixture_excess": fixture_excess,
            "max_response_latency_frames_used": max_latency,
            "response_latency_limit_frames": device.max_response_latency_frames,
            "response_latency_excess_frames": latency_excess,
            "latency_basis": latencies,
            "over_limit": bool(audio_excess or fixture_excess or latency_excess),
        }
        usages.append(item)
        if item["over_limit"]:
            over_limit.append(item)
    return usages, over_limit


def _interaction_assessments(
    project: ParadeProject,
    route_frames: list[RouteFrameState],
    occurrences: list[EventOccurrence],
    scene_metrics: dict[str, SceneMetrics],
    resolution: Resolution,
) -> tuple[dict[int, list[dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    trigger_by_id = {trigger.id: trigger for trigger in project.triggers}
    zone_by_id = {zone.id: zone for zone in project.response_zones}
    by_frame: dict[int, list[dict[str, Any]]] = defaultdict(list)
    episodes: list[dict[str, Any]] = []
    interaction_occurrences = [
        occurrence
        for occurrence in occurrences
        if occurrence.trigger_type == "interaction"
        and occurrence.response_zone_id in zone_by_id
    ]
    suppressed_ids_by_frame = {
        frame: {event.event_id for event in events}
        for frame, events in resolution.suppressed_by_frame.items()
    }
    effective_ids_by_frame = {
        frame: {event.event_id for event in events}
        for frame, events in resolution.effective_by_frame.items()
    }
    for occurrence in sorted(interaction_occurrences, key=lambda item: item.event_id):
        zone = zone_by_id[occurrence.response_zone_id]
        metric = (
            scene_metrics.get(occurrence.lighting_scene_id)
            if occurrence.lighting_scene_id
            else None
        )
        component_frames = {cause: 0 for cause in CAUSE_ORDER}
        raw_severity = {cause: 0.0 for cause in CAUSE_ORDER}
        perceived = 0
        unperceived = 0
        start = max(0, occurrence.effective_frame)
        end = min(len(route_frames), occurrence.end_frame)
        for frame in range(start, end):
            suppressed_here = occurrence.event_id in suppressed_ids_by_frame.get(
                frame,
                set(),
            )
            effective_here = occurrence.event_id in effective_ids_by_frame.get(
                frame,
                set(),
            )
            if not suppressed_here and not effective_here:
                continue
            audience = route_frames[frame].audience
            density_factor = DENSITY_COVERAGE_FACTORS.get(
                audience.density_level,
                1.0,
            )
            effective_threshold = min(0.98, zone.min_coverage_ratio * density_factor)
            coverage_ratio = (
                metric.coverage_ratio
                if metric is not None and effective_here
                else 0.0
            )
            response_offset = metric.response_to_route_offset_m if metric is not None else math.hypot(
                zone.center_along_offset_m,
                zone.center_lateral_offset_m,
            )
            offset_excess = max(0.0, response_offset - zone.perception_radius_m)
            lighting_gap = max(
                0.0,
                (effective_threshold - coverage_ratio) / effective_threshold
                if effective_threshold > 0
                else 0.0,
            )
            suppression_severity = 1.0 if suppressed_here else 0.0
            offset_severity = clamp(
                offset_excess / zone.perception_radius_m,
                0.0,
                1.0,
            )
            raw_severity["priority_suppression"] += suppression_severity
            raw_severity["response_offset"] += offset_severity
            raw_severity["lighting_coverage_gap"] += clamp(lighting_gap, 0.0, 1.0)

            cause: str | None = None
            if suppressed_here:
                cause = "priority_suppression"
            elif offset_excess > TOL:
                cause = "response_offset"
            elif coverage_ratio + TOL < effective_threshold:
                cause = "lighting_coverage_gap"

            if cause is None:
                perceived += 1
            else:
                unperceived += 1
                component_frames[cause] += 1
            item = {
                "event_id": occurrence.event_id,
                "source_trigger_id": occurrence.trigger_id,
                "response_zone_id": occurrence.response_zone_id,
                "status": "perceived" if cause is None else "unperceived",
                "cause": cause,
                "priority": occurrence.priority,
                "suppressed": suppressed_here,
                "coverage_ratio": r6(coverage_ratio),
                "effective_min_coverage_ratio": r6(effective_threshold),
                "response_to_route_offset_m": r6(response_offset),
                "perception_radius_m": r6(zone.perception_radius_m),
                "lighting_gap_severity": r6(clamp(lighting_gap, 0.0, 1.0)),
                "response_offset_severity": r6(offset_severity),
                "priority_suppression_severity": r6(suppression_severity),
                "audience_density": {
                    "slice_id": audience.id,
                    "level": audience.density_level,
                    "estimated_people": audience.estimated_people,
                },
            }
            by_frame[frame].append(item)

        dominant: str | None = None
        if unperceived > 0:
            dominant = max(
                CAUSE_ORDER,
                key=lambda cause: (component_frames[cause], -CAUSE_ORDER.index(cause)),
            )
        episode = {
            "interaction_trigger_id": occurrence.trigger_id,
            "event_id": occurrence.event_id,
            "segment_id": trigger_by_id[occurrence.trigger_id].segment_id,
            "response_zone_id": occurrence.response_zone_id,
            "effective_frame_range": [
                occurrence.effective_frame,
                occurrence.end_frame - 1,
            ],
            "frames_assessed": perceived + unperceived,
            "perceived_frames": perceived,
            "unperceived_frames": unperceived,
            "components": {
                cause: {
                    "frames": component_frames[cause],
                    "share": r6(
                        component_frames[cause] / unperceived if unperceived else 0.0
                    ),
                    "raw_severity_sum": r6(raw_severity[cause]),
                }
                for cause in CAUSE_ORDER
            },
            "dominant_cause": dominant if dominant is not None else "perceived",
            "cause_order": list(CAUSE_ORDER),
        }
        episodes.append(episode)

    for frame in by_frame:
        by_frame[frame].sort(
            key=lambda item: (
                item["source_trigger_id"],
                item["event_id"],
            )
        )

    grouped_episodes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for episode in episodes:
        grouped_episodes[episode["segment_id"]].append(episode)
    segments: list[dict[str, Any]] = []
    for segment_id in sorted(grouped_episodes):
        items = grouped_episodes[segment_id]
        total_unperceived = sum(item["unperceived_frames"] for item in items)
        perceived = sum(item["perceived_frames"] for item in items)
        components = {}
        for cause in CAUSE_ORDER:
            frames = sum(item["components"][cause]["frames"] for item in items)
            components[cause] = {
                "frames": frames,
                "share": r6(frames / total_unperceived if total_unperceived else 0.0),
                "raw_severity_sum": r6(
                    sum(item["components"][cause]["raw_severity_sum"] for item in items)
                ),
            }
        dominant = None
        if total_unperceived > 0:
            dominant = max(
                CAUSE_ORDER,
                key=lambda cause: (components[cause]["frames"], -CAUSE_ORDER.index(cause)),
            )
        segments.append(
            {
                "segment_id": segment_id,
                "interaction_trigger_ids": sorted(
                    item["interaction_trigger_id"] for item in items
                ),
                "response_zone_ids": sorted(
                    {item["response_zone_id"] for item in items}
                ),
                "frames_assessed": perceived + total_unperceived,
                "perceived_frames": perceived,
                "unperceived_frames": total_unperceived,
                "components": components,
                "dominant_cause": dominant if dominant is not None else "perceived",
                "cause_order": list(CAUSE_ORDER),
            }
        )
    episodes.sort(key=lambda item: (item["segment_id"], item["event_id"]))
    return by_frame, episodes, segments


def _operator_advice(perception: list[dict[str, Any]]) -> dict[str, Any]:
    unperceived = [item for item in perception if item["status"] == "unperceived"]
    if not unperceived:
        return {"action": "hold", "reasons": []}
    causes = {item["cause"] for item in unperceived if item["cause"]}
    levels = {item["audience_density"]["level"] for item in unperceived}
    if "priority_suppression" in causes:
        action = "raise_interaction_priority"
        reasons = ["互动事件被高优先级或显式冲突声明压制"]
    elif "response_offset" in causes:
        action = "reposition_response_zone"
        reasons = ["响应区中心超出感知半径"]
    elif "lighting_coverage_gap" in causes:
        action = "boost_lighting"
        reasons = ["灯光投射覆盖不足"]
        if levels & {"high", "very_high"}:
            reasons.append("高密度观众进一步抬高感知覆盖门槛")
    else:
        action = "hold"
        reasons = []
    return {"action": action, "reasons": reasons}


def _assemble_frames(
    project: ParadeProject,
    route_frames: list[RouteFrameState],
    occurrences: list[EventOccurrence],
    resolution: Resolution,
    scene_metrics: dict[str, SceneMetrics],
    perception_by_frame: dict[int, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[int]]:
    candidates_by_frame: dict[int, list[EventOccurrence]] = defaultdict(list)
    for event in occurrences:
        candidates_by_frame[event.trigger_frame].append(event)

    frames: list[dict[str, Any]] = []
    empty_candidates: list[int] = []
    for route_frame in route_frames:
        frame = route_frame.frame
        candidates = sorted(
            candidates_by_frame.get(frame, []),
            key=lambda item: (item.trigger_id, item.event_id),
        )
        if not candidates:
            empty_candidates.append(frame)
        active_events = sorted(
            resolution.effective_by_frame.get(frame, []),
            key=lambda item: (item.effective_frame, item.event_id),
        )
        suppressed_events = sorted(
            resolution.suppressed_by_frame.get(frame, []),
            key=lambda item: (item.effective_frame, item.event_id),
        )
        device_usage, over_limit = _device_limits(project, active_events)
        scene_ids: list[str] = []
        for event in active_events:
            if event.lighting_scene_id and event.lighting_scene_id not in scene_ids:
                scene_ids.append(event.lighting_scene_id)
        lighting_coverage = []
        for scene_id in sorted(scene_ids):
            metric = scene_metrics.get(scene_id)
            if metric is None:
                continue
            item = _scene_metric_dict(metric)
            item["active_event_ids"] = sorted(
                event.event_id
                for event in active_events
                if event.lighting_scene_id == scene_id
            )
            lighting_coverage.append(item)
        perception = perception_by_frame.get(frame, [])
        warnings = route_frame.warnings
        frames.append(
            {
                "frame": frame,
                "requested_mileage_m": r6(route_frame.requested_mileage_m),
                "mileage_m": r6(route_frame.mileage_m),
                "position": point_dict(route_frame.position),
                "segment_id": route_frame.segment_id,
                "segment_index": route_frame.segment_index,
                "segment_local_mileage_m": r6(route_frame.segment_local_mileage_m),
                "segment_boundary": {
                    "rule": (
                        "末段 [start_m, end_m]"
                        if route_frame.segment_index == len(project.route_segments) - 1
                        else "内部段 [start_m, end_m) 且边界重合归后一段"
                    ),
                    "warnings": copy.deepcopy(warnings),
                },
                "warnings": copy.deepcopy(warnings),
                "audience_density": {
                    "slice_id": route_frame.audience.id,
                    "level": route_frame.audience.density_level,
                    "estimated_people": route_frame.audience.estimated_people,
                },
                "candidate_events": [_candidate_dict(event) for event in candidates],
                "effective_events": [
                    _effective_event_dict(event) for event in active_events
                ],
                "suppressed_events": [
                    _suppressed_event_dict(event) for event in suppressed_events
                ],
                "lighting_coverage": lighting_coverage,
                "device_usage": device_usage,
                "over_limit_devices": over_limit,
                "interaction_perception": copy.deepcopy(perception),
                "operator_advice": _operator_advice(perception),
            }
        )
    return frames, empty_candidates


def compile_project(
    project: ParadeProject,
    *,
    baseline: CompiledProject | None = None,
    affected_trigger_ids: Iterable[str] | None = None,
    affected_scene_ids: Iterable[str] | None = None,
) -> CompiledProject:
    errors = validate_project(project)
    route_frames = _route_frame_states(project) if not errors else []
    if errors:
        return CompiledProject(
            project=project,
            route_frames=[],
            occurrences=[],
            resolution=Resolution([], [], [], errors=[]),
            scene_metrics={},
            frames=[],
            interaction_episodes=[],
            interaction_segments=[],
            validation_errors=errors,
        )

    affected_triggers = (
        set(affected_trigger_ids)
        if affected_trigger_ids is not None
        else {trigger.id for trigger in project.triggers}
    )
    affected_scenes = (
        set(affected_scene_ids)
        if affected_scene_ids is not None
        else {scene.id for scene in project.lighting_scenes}
    )
    occurrences, recomputed, reused, occurrence_warnings = _build_occurrences(
        project,
        route_frames,
        baseline=baseline,
        affected_trigger_ids=affected_triggers,
    )
    resolution = _resolve_events(project, occurrences, len(route_frames))
    layout, _ = route_layout(project)
    zone_data = _zone_geometry(project, layout)
    baseline_scene_metrics = baseline.scene_metrics if baseline else {}
    scene_metrics: dict[str, SceneMetrics] = {}
    recomputed_scenes: list[str] = []
    reused_scenes: list[str] = []
    for scene in project.lighting_scenes:
        if scene.id not in affected_scenes and scene.id in baseline_scene_metrics:
            scene_metrics[scene.id] = copy.deepcopy(baseline_scene_metrics[scene.id])
            reused_scenes.append(scene.id)
        else:
            recomputed_scenes.append(scene.id)
    if recomputed_scenes:
        recomputed_metrics = _lighting_scene_metrics(project, layout, zone_data)
        for scene_id in recomputed_scenes:
            if scene_id in recomputed_metrics:
                scene_metrics[scene_id] = recomputed_metrics[scene_id]
    perception_by_frame, episodes, interaction_segments = _interaction_assessments(
        project,
        route_frames,
        occurrences,
        scene_metrics,
        resolution,
    )
    frames, _ = _assemble_frames(
        project,
        route_frames,
        occurrences,
        resolution,
        scene_metrics,
        perception_by_frame,
    )
    return CompiledProject(
        project=project,
        route_frames=route_frames,
        occurrences=occurrences,
        resolution=resolution,
        scene_metrics=scene_metrics,
        frames=frames,
        interaction_episodes=episodes,
        interaction_segments=interaction_segments,
        validation_errors=[],
        occurrence_warnings=occurrence_warnings,
        recomputed_trigger_ids=sorted(recomputed),
        reused_trigger_ids=sorted(reused),
        recomputed_scene_ids=sorted(recomputed_scenes),
        reused_scene_ids=sorted(reused_scenes),
    )


def _route_report(project: ParadeProject, route_frames: list[RouteFrameState]) -> dict[str, Any]:
    layout, total = route_layout(project)
    segments = []
    for index, segment in enumerate(project.route_segments):
        values = layout[segment.id]
        segments.append(
            {
                "id": segment.id,
                "label": segment.label,
                "index": index,
                "start_mileage_m": r6(values["start"]),
                "end_mileage_m": r6(values["end"]),
                "length_m": r6(values["length"]),
                "boundary_rule": (
                    "[start_m, end_m]"
                    if index == len(project.route_segments) - 1
                    else "[start_m, end_m)"
                ),
                "polyline": [point_dict(point) for point in segment.points],
            }
        )
    segment_frame_ranges = []
    for segment in project.route_segments:
        indexes = [
            state.frame for state in route_frames if state.segment_id == segment.id
        ]
        segment_frame_ranges.append(
            {
                "segment_id": segment.id,
                "first_frame": min(indexes) if indexes else None,
                "last_frame": max(indexes) if indexes else None,
                "frame_count": len(indexes),
            }
        )
    return {
        "speed_m_per_frame": r6(project.speed_m_per_frame),
        "total_length_m": r6(total),
        "frame_count": len(route_frames),
        "boundary_rule": (
            "内部段使用 [start_m, end_m)，精确落在内部边界时归入后一段；"
            "末段使用 [start_m, end_m]；越过总长时里程截断并输出 W_ROUTE_OVERSHOOT。"
        ),
        "segments": segments,
        "segment_frame_ranges": segment_frame_ranges,
    }


def _zone_report(
    project: ParadeProject,
    layout: dict[str, dict[str, float]],
) -> list[dict[str, Any]]:
    zones = _zone_geometry(project, layout)
    output = []
    for zone in project.response_zones:
        item = zones[zone.id]
        output.append(
            {
                "id": zone.id,
                "label": zone.label,
                "segment_id": zone.segment_id,
                "anchor_mileage_m": r6(item["anchor_mileage_m"]),
                "polygon": [point_dict(point) for point in item["polygon"]],
                "area_m2": r6(item["area_m2"]),
                "center": point_dict(item["center"]),
                "perception_radius_m": r6(zone.perception_radius_m),
                "response_to_route_offset_m": r6(item["response_to_route_offset_m"]),
                "min_coverage_ratio": r6(zone.min_coverage_ratio),
            }
        )
    return output


def _scene_report(
    project: ParadeProject,
    scene_metrics: dict[str, SceneMetrics],
) -> list[dict[str, Any]]:
    output = []
    for scene in project.lighting_scenes:
        radius = scene.install_height_m * math.tan(
            math.radians(scene.beam_angle_deg) / 2.0
        )
        metric = scene_metrics.get(scene.id)
        output.append(
            {
                "id": scene.id,
                "label": scene.label,
                "trigger_id": scene.trigger_id,
                "response_zone_id": scene.response_zone_id,
                "fixture_count": scene.fixture_count,
                "beam_angle_deg": r6(scene.beam_angle_deg),
                "install_height_m": r6(scene.install_height_m),
                "fixture_spacing_m": r6(scene.fixture_spacing_m),
                "ground_projection_radius_m": r6(radius),
                "fixture_centers": (
                    [point_dict(point) for point in metric.fixture_centers]
                    if metric
                    else []
                ),
                "fixture_footprints": (
                    [
                        [point_dict(point) for point in footprint]
                        for footprint in metric.fixture_footprints
                    ]
                    if metric
                    else []
                ),
                "coverage": _scene_metric_dict(metric) if metric else None,
            }
        )
    return output


def _device_over_limit_summary(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for frame in frames:
        for item in frame["over_limit_devices"]:
            grouped[item["device_id"]].append(
                {
                    "frame": frame["frame"],
                    **item,
                }
            )
    output = []
    for device_id in sorted(grouped):
        items = grouped[device_id]
        item_frames = [item["frame"] for item in items]
        output.append(
            {
                "device_id": device_id,
                "device_label": items[0]["device_label"],
                "over_limit_frame_count": len(items),
                "first_over_limit_frame": min(item_frames),
                "last_over_limit_frame": max(item_frames),
                "max_audio_channel_excess": max(
                    item["audio_channel_excess"] for item in items
                ),
                "max_light_fixture_excess": max(
                    item["light_fixture_excess"] for item in items
                ),
                "max_response_latency_excess_frames": max(
                    item["response_latency_excess_frames"] for item in items
                ),
                "max_audio_channels_used": max(
                    item["audio_channels_used"] for item in items
                ),
                "max_light_fixtures_used": max(
                    item["light_fixtures_used"] for item in items
                ),
                "max_response_latency_frames_used": max(
                    item["max_response_latency_frames_used"] for item in items
                ),
                "affected_event_ids": sorted(
                    {
                        event_id
                        for item in items
                        for event_id in item["active_event_ids"]
                    }
                ),
            }
        )
    return output


def build_report(compiled: CompiledProject) -> dict[str, Any]:
    project = compiled.project
    errors = list(compiled.validation_errors) + list(compiled.resolution.errors)
    try:
        layout, _total_length = route_layout(project) if project.route_segments else ({}, 0.0)
        route_report = (
            _route_report(project, compiled.route_frames)
            if layout
            else {
                "speed_m_per_frame": r6(project.speed_m_per_frame),
                "total_length_m": 0.0,
                "frame_count": 0,
                "boundary_rule": "",
                "segments": [],
                "segment_frame_ranges": [],
            }
        )
        zone_report = _zone_report(project, layout) if layout else []
        scene_report = _scene_report(project, compiled.scene_metrics)
    except Exception as exception:  # pragma: no cover - defensive boundary
        errors.append(
            BusinessError(
                "E055_GEOMETRY_COMPILE_FAILED",
                "路线或投射几何无法完成编译",
                "geometry",
                {"exception": f"{type(exception).__name__}: {exception}"},
            )
        )
        route_report = {
            "speed_m_per_frame": 0.0,
            "total_length_m": 0.0,
            "frame_count": 0,
            "boundary_rule": "",
            "segments": [],
            "segment_frame_ranges": [],
        }
        zone_report = []
        scene_report = []
    warnings: list[dict[str, Any]] = []
    warnings.extend(copy.deepcopy(compiled.occurrence_warnings))
    for frame in compiled.frames:
        warnings.extend(copy.deepcopy(frame["warnings"]))
    coverage_summary = [
        _scene_metric_dict(metric)
        for _, metric in sorted(compiled.scene_metrics.items())
    ]
    report = {
        "schema_version": "parade-experience-report/1.0",
        "project_fingerprint": project.fingerprint,
        "seed": project.seed,
        "deterministic": True,
        "project": project_to_dict(project),
        "route": route_report,
        "trigger_points": [
            {
                "id": trigger.id,
                "segment_id": trigger.segment_id,
                "at_mileage_m": r6(trigger.at_mileage_m),
                "window_m": [
                    r6(trigger.at_mileage_m - trigger.window_before_m),
                    r6(trigger.at_mileage_m + trigger.window_after_m),
                ],
                "trigger_type": trigger.trigger_type,
                "event_kind": trigger.event_kind,
                "priority": trigger.priority,
                "delay_frames": trigger.delay_frames,
                "duration_frames": trigger.duration_frames,
                "device_id": trigger.device_id,
                "source_trigger_id": trigger.id,
                "lighting_scene_id": trigger.lighting_scene_id,
                "response_zone_id": trigger.response_zone_id,
                "label": trigger.label,
            }
            for trigger in project.triggers
        ],
        "devices": [
            {
                "id": device.id,
                "label": device.label,
                "max_audio_channels": device.max_audio_channels,
                "max_light_fixtures": device.max_light_fixtures,
                "max_response_latency_frames": device.max_response_latency_frames,
            }
            for device in project.devices
        ],
        "response_zones": zone_report,
        "lighting_scenes": scene_report,
        "lighting_coverage_summary": coverage_summary,
        "device_over_limit_summary": _device_over_limit_summary(compiled.frames),
        "conflict_declarations": [
            {
                "id": conflict.id,
                "key": conflict.key,
                "trigger_ids": list(conflict.trigger_ids),
                "policy": conflict.policy,
                "winner_trigger_id": conflict.winner_trigger_id,
                "label": conflict.label,
            }
            for conflict in project.conflicts
        ],
        "frames": compiled.frames,
        "empty_candidate_frames": [
            frame["frame"]
            for frame in compiled.frames
            if not frame["candidate_events"]
        ],
        "adjudications": compiled.resolution.adjudications,
        "interaction_episodes": compiled.interaction_episodes,
        "interaction_segments": compiled.interaction_segments,
        "summary": {
            "frame_count": len(compiled.frames),
            "candidate_event_count": sum(
                len(frame["candidate_events"]) for frame in compiled.frames
            ),
            "empty_candidate_frame_count": sum(
                1 for frame in compiled.frames if not frame["candidate_events"]
            ),
            "effective_event_frame_instances": sum(
                len(frame["effective_events"]) for frame in compiled.frames
            ),
            "suppressed_event_frame_instances": sum(
                len(frame["suppressed_events"]) for frame in compiled.frames
            ),
            "adjudication_count": len(compiled.resolution.adjudications),
            "fully_uncovered_scene_ids": sorted(
                metric.scene_id
                for metric in compiled.scene_metrics.values()
                if metric.fully_uncovered
            ),
            "over_limit_device_frame_instances": sum(
                len(frame["over_limit_devices"]) for frame in compiled.frames
            ),
            "over_limit_device_ids": sorted(
                {
                    item["device_id"]
                    for frame in compiled.frames
                    for item in frame["over_limit_devices"]
                }
            ),
            "interaction_dominant_causes": {
                item["segment_id"]: item["dominant_cause"]
                for item in compiled.interaction_segments
            },
        },
        "warnings": warnings,
        "business_errors": [error.to_dict() for error in errors],
        "recomputation": {
            "recomputed_trigger_ids": compiled.recomputed_trigger_ids,
            "reused_trigger_ids": compiled.reused_trigger_ids,
            "recomputed_scene_ids": compiled.recomputed_scene_ids,
            "reused_scene_ids": compiled.reused_scene_ids,
        },
    }
    return report


def frame_result_sha256(frames: list[dict[str, Any]]) -> str:
    return hashlib.sha256(canonical_json(frames).encode("utf-8")).hexdigest()


def _first_value_diff(left: Any, right: Any, path: str = "$") -> dict[str, Any] | None:
    if type(left) is not type(right):
        return {"path": path, "left": left, "right": right}
    if isinstance(left, dict):
        for key in sorted(set(left) | set(right)):
            if key not in left:
                return {"path": f"{path}.{key}", "left": "<missing>", "right": right[key]}
            if key not in right:
                return {"path": f"{path}.{key}", "left": left[key], "right": "<missing>"}
            difference = _first_value_diff(left[key], right[key], f"{path}.{key}")
            if difference:
                return difference
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return {"path": f"{path}.length", "left": len(left), "right": len(right)}
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            difference = _first_value_diff(left_item, right_item, f"{path}[{index}]")
            if difference:
                return difference
        return None
    if left != right:
        return {"path": path, "left": left, "right": right}
    return None


def compare_frame_results(
    incremental_frames: list[dict[str, Any]],
    full_frames: list[dict[str, Any]],
    segment_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    incremental_by_frame = {frame["frame"]: frame for frame in incremental_frames}
    full_by_frame = {frame["frame"]: frame for frame in full_frames}
    all_frames = sorted(set(incremental_by_frame) | set(full_by_frame))
    first_mismatch = None
    for frame_index in all_frames:
        left = incremental_by_frame.get(frame_index)
        right = full_by_frame.get(frame_index)
        if left is None or right is None:
            first_mismatch = {
                "frame": frame_index,
                "segment_id": (right or left).get("segment_id"),
                "path": "$",
                "incremental": left,
                "full": right,
            }
            break
        difference = _first_value_diff(left, right)
        if difference:
            first_mismatch = {
                "frame": frame_index,
                "segment_id": right.get("segment_id"),
                "path": difference["path"],
                "incremental_value": difference["left"],
                "full_value": difference["right"],
            }
            break

    segment_results = []
    resolved_segment_ids = sorted(
        set(segment_ids or [])
        | {
            frame.get("segment_id")
            for frame in full_frames + incremental_frames
            if frame.get("segment_id")
        }
    )
    for segment_id in resolved_segment_ids:
        increment_segment = {
            frame["frame"]: frame
            for frame in incremental_frames
            if frame.get("segment_id") == segment_id
        }
        full_segment = {
            frame["frame"]: frame
            for frame in full_frames
            if frame.get("segment_id") == segment_id
        }
        segment_first_mismatch = None
        for frame_index in sorted(set(increment_segment) | set(full_segment)):
            left = increment_segment.get(frame_index)
            right = full_segment.get(frame_index)
            if left is None or right is None:
                segment_first_mismatch = {
                    "frame": frame_index,
                    "path": "$",
                    "incremental": left,
                    "full": right,
                }
                break
            difference = _first_value_diff(left, right)
            if difference:
                segment_first_mismatch = {
                    "frame": frame_index,
                    "path": difference["path"],
                    "incremental_value": difference["left"],
                    "full_value": difference["right"],
                }
                break
        segment_results.append(
            {
                "segment_id": segment_id,
                "compared_frames": len(set(increment_segment) | set(full_segment)),
                "match": segment_first_mismatch is None,
                "first_mismatch": segment_first_mismatch,
            }
        )

    return {
        "match": first_mismatch is None,
        "compared_frames": len(all_frames),
        "compared_segments": len(segment_results),
        "incremental_frame_sha256": frame_result_sha256(incremental_frames),
        "full_frame_sha256": frame_result_sha256(full_frames),
        "first_mismatch": first_mismatch,
        "segment_results": segment_results,
    }


class ParadeEngine:
    """Convenience wrapper around the deterministic compile pipeline."""

    def __init__(self, project: ParadeProject):
        self.project = project

    def compile(self) -> CompiledProject:
        return compile_project(self.project)

    def report(self) -> dict[str, Any]:
        return build_report(self.compile())

    @staticmethod
    def to_json(report: dict[str, Any], pretty: bool = True) -> str:
        return json.dumps(
            report,
            ensure_ascii=False,
            sort_keys=True,
            indent=2 if pretty else None,
            separators=None if pretty else (",", ":"),
        )
