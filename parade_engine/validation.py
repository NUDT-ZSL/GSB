"""Business validation with explicit, non-silent error codes."""

from __future__ import annotations

import math
from collections import Counter

from .geometry import polyline_length
from .generator import project_frame_count, route_layout
from .models import (
    BusinessError,
    ParadeProject,
    TRIGGER_EVENT_KINDS,
)


TOL = 1e-6


def validate_project(project: ParadeProject) -> list[BusinessError]:
    errors: list[BusinessError] = []

    if project.schema_version != "1.0":
        errors.append(
            BusinessError(
                "E001_SCHEMA_UNSUPPORTED",
                f"不支持的工程 schema_version: {project.schema_version}",
                "schema_version",
            )
        )
    if not project.route_segments:
        errors.append(BusinessError("E002_ROUTE_EMPTY", "路线至少需要一个巡游段", "route_segments"))
    if not isinstance(project.speed_m_per_frame, (int, float)) or not math.isfinite(
        float(project.speed_m_per_frame)
    ) or project.speed_m_per_frame <= 0:
        errors.append(
            BusinessError(
                "E003_INVALID_SPEED",
                "speed_m_per_frame 必须是大于零的有限数值",
                "speed_m_per_frame",
            )
        )

    id_groups = [
        ("route_segments", [segment.id for segment in project.route_segments]),
        ("triggers", [trigger.id for trigger in project.triggers]),
        ("devices", [device.id for device in project.devices]),
        ("response_zones", [zone.id for zone in project.response_zones]),
        ("lighting_scenes", [scene.id for scene in project.lighting_scenes]),
        ("conflicts", [conflict.id for conflict in project.conflicts]),
        ("audience_slices", [audience.id for audience in project.audience_slices]),
    ]
    seen: dict[str, str] = {}
    for group_name, ids in id_groups:
        for index, entity_id in enumerate(ids):
            if not entity_id:
                errors.append(
                    BusinessError(
                        "E004_EMPTY_ID",
                        f"{group_name}[{index}] 缺少 id",
                        f"{group_name}[{index}].id",
                    )
                )
                continue
            if entity_id in seen:
                errors.append(
                    BusinessError(
                        "E005_DUPLICATE_ID",
                        f"id 重复: {entity_id}",
                        f"{group_name}[{index}].id",
                        {"first_path": seen[entity_id], "duplicate": entity_id},
                    )
                )
            else:
                seen[entity_id] = f"{group_name}[{index}].id"

    layout, total_length = route_layout(project)
    for index, segment in enumerate(project.route_segments):
        path = f"route_segments[{index}]"
        if len(segment.points) < 2:
            errors.append(
                BusinessError(
                    "E006_SEGMENT_TOO_SHORT",
                    f"巡游段 {segment.id} 至少需要两个折线点",
                    f"{path}.points",
                )
            )
            continue
        for point_index, point in enumerate(segment.points):
            if len(point) != 2 or not all(
                isinstance(value, (int, float)) and math.isfinite(float(value)) for value in point
            ):
                errors.append(
                    BusinessError(
                        "E007_INVALID_POINT",
                        f"巡游段 {segment.id} 的点坐标无效",
                        f"{path}.points[{point_index}]",
                    )
                )
        length = polyline_length(segment.points)
        if length <= TOL:
            errors.append(
                BusinessError(
                    "E008_ZERO_LENGTH_SEGMENT",
                    f"巡游段 {segment.id} 折线长度必须大于零",
                    f"{path}.points",
                )
            )

    trigger_by_id = {trigger.id: trigger for trigger in project.triggers}
    device_ids = {device.id for device in project.devices}
    zone_by_id = {zone.id: zone for zone in project.response_zones}
    scene_by_id = {scene.id: scene for scene in project.lighting_scenes}

    for index, device in enumerate(project.devices):
        path = f"devices[{index}]"
        for field_name in (
            "max_audio_channels",
            "max_light_fixtures",
            "max_response_latency_frames",
        ):
            value = getattr(device, field_name)
            if not isinstance(value, int) or value < 0:
                errors.append(
                    BusinessError(
                        "E009_INVALID_DEVICE_CAPACITY",
                        f"设备 {device.id} 的 {field_name} 必须是非负整数",
                        f"{path}.{field_name}",
                    )
                )

    for index, trigger in enumerate(project.triggers):
        path = f"triggers[{index}]"
        if trigger.segment_id not in layout:
            errors.append(
                BusinessError(
                    "E010_TRIGGER_UNKNOWN_SEGMENT",
                    f"触发点 {trigger.id} 引用了不存在的巡游段 {trigger.segment_id}",
                    f"{path}.segment_id",
                )
            )
            continue
        segment_layout = layout[trigger.segment_id]
        if trigger.local_mileage_m < -TOL or trigger.local_mileage_m > segment_layout["length"] + TOL:
            errors.append(
                BusinessError(
                    "E011_TRIGGER_OUTSIDE_SEGMENT",
                    f"触发点 {trigger.id} 的段内里程超出巡游段长度",
                    f"{path}.local_mileage_m",
                    {
                        "local_mileage_m": trigger.local_mileage_m,
                        "segment_length_m": segment_layout["length"],
                    },
                )
            )
        expected_global = segment_layout["start"] + trigger.local_mileage_m
        if abs(expected_global - trigger.at_mileage_m) > TOL:
            errors.append(
                BusinessError(
                    "E012_TRIGGER_MILEAGE_MISMATCH",
                    f"触发点 {trigger.id} 的全局里程与段内里程不一致",
                    f"{path}.at_mileage_m",
                    {
                        "at_mileage_m": trigger.at_mileage_m,
                        "expected": expected_global,
                    },
                )
            )
        if trigger.trigger_type not in TRIGGER_EVENT_KINDS:
            errors.append(
                BusinessError(
                    "E013_UNKNOWN_TRIGGER_TYPE",
                    f"触发点 {trigger.id} 的触发类型无效: {trigger.trigger_type}",
                    f"{path}.trigger_type",
                )
            )
        elif trigger.event_kind != TRIGGER_EVENT_KINDS[trigger.trigger_type]:
            errors.append(
                BusinessError(
                    "E014_EVENT_KIND_MISMATCH",
                    f"触发点 {trigger.id} 的触发类型与声光事件类型不匹配",
                    f"{path}.event_kind",
                    {
                        "trigger_type": trigger.trigger_type,
                        "event_kind": trigger.event_kind,
                        "expected": TRIGGER_EVENT_KINDS[trigger.trigger_type],
                    },
                )
            )
        if trigger.window_before_m < 0 or trigger.window_after_m < 0:
            errors.append(
                BusinessError(
                    "E015_INVALID_TRIGGER_WINDOW",
                    f"触发点 {trigger.id} 的命中窗口不能为负",
                    path,
                )
            )
        if trigger.delay_frames < 0 or trigger.duration_frames <= 0:
            errors.append(
                BusinessError(
                    "E016_INVALID_EVENT_TIMING",
                    f"触发点 {trigger.id} 的延迟必须非负且持续时间必须大于零",
                    path,
                )
            )
        if trigger.audio_channels < 0 or trigger.light_fixtures < 0:
            errors.append(
                BusinessError(
                    "E017_INVALID_RESOURCE_DEMAND",
                    f"触发点 {trigger.id} 的音频通道数或灯组数不能为负",
                    path,
                )
            )
        if trigger.device_id not in device_ids:
            errors.append(
                BusinessError(
                    "E018_TRIGGER_UNKNOWN_DEVICE",
                    f"触发点 {trigger.id} 引用了不存在的设备 {trigger.device_id}",
                    f"{path}.device_id",
                )
            )
        if trigger.lighting_scene_id is not None and trigger.lighting_scene_id not in scene_by_id:
            errors.append(
                BusinessError(
                    "E019_TRIGGER_UNKNOWN_SCENE",
                    f"触发点 {trigger.id} 引用了不存在的灯光场景 {trigger.lighting_scene_id}",
                    f"{path}.lighting_scene_id",
                )
            )
        if trigger.response_zone_id is not None and trigger.response_zone_id not in zone_by_id:
            errors.append(
                BusinessError(
                    "E020_TRIGGER_UNKNOWN_ZONE",
                    f"触发点 {trigger.id} 引用了不存在的响应区 {trigger.response_zone_id}",
                    f"{path}.response_zone_id",
                )
            )
        if trigger.trigger_type == "interaction":
            if trigger.response_zone_id is None:
                errors.append(
                    BusinessError(
                        "E048_REQUIRED_DEPENDENCY_MISSING",
                        f"互动触发点 {trigger.id} 未声明 response_zone_id",
                        f"{path}.response_zone_id",
                    )
                )
            if trigger.lighting_scene_id is None:
                errors.append(
                    BusinessError(
                        "E048_REQUIRED_DEPENDENCY_MISSING",
                        f"互动触发点 {trigger.id} 未声明 lighting_scene_id",
                        f"{path}.lighting_scene_id",
                    )
                )
        if trigger.trigger_type == "lighting" and trigger.lighting_scene_id is None:
            errors.append(
                BusinessError(
                    "E048_REQUIRED_DEPENDENCY_MISSING",
                    f"灯光触发点 {trigger.id} 未声明 lighting_scene_id",
                    f"{path}.lighting_scene_id",
                )
            )
        if trigger.audio_channels > 0 and trigger.device_id in device_ids:
            device = next(device for device in project.devices if device.id == trigger.device_id)
            if device.max_audio_channels == 0:
                errors.append(
                    BusinessError(
                        "E021_DEVICE_KIND_MISMATCH",
                        f"触发点 {trigger.id} 向无音频能力的设备 {device.id} 请求音频通道",
                        f"{path}.device_id",
                    )
                )
        if trigger.light_fixtures > 0 and trigger.device_id in device_ids:
            device = next(device for device in project.devices if device.id == trigger.device_id)
            if device.max_light_fixtures == 0:
                errors.append(
                    BusinessError(
                        "E021_DEVICE_KIND_MISMATCH",
                        f"触发点 {trigger.id} 向无灯组能力的设备 {device.id} 请求灯组",
                        f"{path}.device_id",
                    )
                )
        if trigger.lighting_scene_id in scene_by_id:
            scene = scene_by_id[trigger.lighting_scene_id]
            if trigger.light_fixtures > scene.fixture_count:
                errors.append(
                    BusinessError(
                        "E049_SCENE_CAPACITY_EXCEEDED",
                        f"触发点 {trigger.id} 请求的灯组数超过场景 {scene.id} 的实际灯组数",
                        f"{path}.light_fixtures",
                        {
                            "requested_light_fixtures": trigger.light_fixtures,
                            "scene_fixture_count": scene.fixture_count,
                        },
                    )
                )

    for index, zone in enumerate(project.response_zones):
        path = f"response_zones[{index}]"
        if zone.segment_id not in layout:
            errors.append(
                BusinessError(
                    "E022_ZONE_UNKNOWN_SEGMENT",
                    f"响应区 {zone.id} 引用了不存在的巡游段 {zone.segment_id}",
                    f"{path}.segment_id",
                )
            )
            continue
        segment_length = layout[zone.segment_id]["length"]
        if zone.local_anchor_mileage_m < -TOL or zone.local_anchor_mileage_m > segment_length + TOL:
            errors.append(
                BusinessError(
                    "E023_ZONE_OUTSIDE_SEGMENT",
                    f"响应区 {zone.id} 的锚点超出巡游段",
                    f"{path}.local_anchor_mileage_m",
                )
            )
        if zone.half_length_m <= 0 or zone.half_width_m <= 0:
            errors.append(
                BusinessError(
                    "E024_INVALID_ZONE_SIZE",
                    f"响应区 {zone.id} 的长宽必须大于零",
                    path,
                )
            )
        if zone.perception_radius_m <= 0:
            errors.append(
                BusinessError(
                    "E025_INVALID_PERCEPTION_RADIUS",
                    f"响应区 {zone.id} 的感知半径必须大于零",
                    f"{path}.perception_radius_m",
                )
            )
        if not 0 < zone.min_coverage_ratio <= 1:
            errors.append(
                BusinessError(
                    "E026_INVALID_COVERAGE_THRESHOLD",
                    f"响应区 {zone.id} 的最小覆盖比例必须在 (0, 1] 内",
                    f"{path}.min_coverage_ratio",
                )
            )
    for index, scene in enumerate(project.lighting_scenes):
        path = f"lighting_scenes[{index}]"
        if scene.trigger_id not in trigger_by_id:
            errors.append(
                BusinessError(
                    "E028_SCENE_UNKNOWN_TRIGGER",
                    f"灯光场景 {scene.id} 引用了不存在的触发点 {scene.trigger_id}",
                    f"{path}.trigger_id",
                )
            )
        if scene.response_zone_id not in zone_by_id:
            errors.append(
                BusinessError(
                    "E029_SCENE_UNKNOWN_ZONE",
                    f"灯光场景 {scene.id} 引用了不存在的响应区 {scene.response_zone_id}",
                    f"{path}.response_zone_id",
                )
            )
        if not isinstance(scene.fixture_count, int) or not 1 <= scene.fixture_count <= 10:
            errors.append(
                BusinessError(
                    "E030_SCENE_FIXTURE_RANGE",
                    f"灯光场景 {scene.id} 的灯组数量必须在 1..10 内",
                    f"{path}.fixture_count",
                )
            )
        if not 0 < scene.beam_angle_deg < 180:
            errors.append(
                BusinessError(
                    "E031_SCENE_BEAM_ANGLE",
                    f"灯光场景 {scene.id} 的投射角必须在 (0, 180) 内",
                    f"{path}.beam_angle_deg",
                )
            )
        if scene.install_height_m <= 0:
            errors.append(
                BusinessError(
                    "E032_SCENE_HEIGHT",
                    f"灯光场景 {scene.id} 的安装高度必须大于零",
                    f"{path}.install_height_m",
                )
            )
        if scene.fixture_spacing_m < 0:
            errors.append(
                BusinessError(
                    "E033_SCENE_SPACING",
                    f"灯光场景 {scene.id} 的灯组间距不能为负",
                    f"{path}.fixture_spacing_m",
                )
            )

    for index, conflict in enumerate(project.conflicts):
        path = f"conflicts[{index}]"
        if len(conflict.trigger_ids) != 2:
            errors.append(
                BusinessError(
                    "E034_CONFLICT_PAIR_INVALID",
                    f"冲突声明 {conflict.id} 必须且只能引用两个触发点",
                    f"{path}.trigger_ids",
                )
            )
            continue
        first, second = conflict.trigger_ids
        if first == second:
            errors.append(
                BusinessError(
                    "E034_CONFLICT_PAIR_INVALID",
                    f"冲突声明 {conflict.id} 不能引用同一个触发点两次",
                    f"{path}.trigger_ids",
                )
            )
        for trigger_id in conflict.trigger_ids:
            if trigger_id not in trigger_by_id:
                errors.append(
                    BusinessError(
                        "E035_CONFLICT_MISSING_DEPENDENCY",
                        f"冲突声明 {conflict.id} 的依赖触发点 {trigger_id} 不存在",
                        f"{path}.trigger_ids",
                        {"missing_trigger_id": trigger_id, "conflict_key": conflict.key},
                    )
                )
        if conflict.policy not in {"higher_priority", "explicit_winner"}:
            errors.append(
                BusinessError(
                    "E036_CONFLICT_POLICY",
                    f"冲突声明 {conflict.id} 的策略无效: {conflict.policy}",
                    f"{path}.policy",
                )
            )
        elif conflict.policy == "explicit_winner":
            if conflict.winner_trigger_id not in conflict.trigger_ids:
                errors.append(
                    BusinessError(
                        "E037_CONFLICT_WINNER_MISSING",
                        f"冲突声明 {conflict.id} 必须指定其引用触发点之一为显式胜者",
                        f"{path}.winner_trigger_id",
                    )
                )
        elif conflict.policy == "higher_priority":
            first_trigger = trigger_by_id.get(first)
            second_trigger = trigger_by_id.get(second)
            if first_trigger and second_trigger and first_trigger.priority == second_trigger.priority:
                errors.append(
                    BusinessError(
                        "E038_CONFLICT_PRIORITY_TIE",
                        f"冲突声明 {conflict.id} 使用优先级策略但双方优先级相同",
                        f"{path}.policy",
                        {
                            "priority": first_trigger.priority,
                            "trigger_ids": list(conflict.trigger_ids),
                        },
                    )
                )
        if not conflict.key:
            errors.append(
                BusinessError(
                    "E039_CONFLICT_KEY_MISSING",
                    f"冲突声明 {conflict.id} 缺少稳定的冲突声明键",
                    f"{path}.key",
                )
            )

    try:
        frame_count = project_frame_count(project)
    except (ValueError, ZeroDivisionError):
        frame_count = 0
    if not project.audience_slices:
        errors.append(
            BusinessError(
                "E050_AUDIENCE_SLICES_EMPTY",
                "观众密度时间片序列不能为空",
                "audience_slices",
            )
        )
    elif frame_count > 0:
        sorted_slices = sorted(project.audience_slices, key=lambda item: item.start_frame)
        expected_start = 0
        for index, audience in enumerate(sorted_slices):
            path = f"audience_slices[{index}]"
            if audience.start_frame != expected_start:
                errors.append(
                    BusinessError(
                        "E051_AUDIENCE_SLICE_GAP",
                        "观众密度时间片必须从第 0 帧开始且连续覆盖",
                        f"{path}.start_frame",
                        {"expected": expected_start, "actual": audience.start_frame},
                    )
                )
            if audience.end_frame <= audience.start_frame:
                errors.append(
                    BusinessError(
                        "E052_AUDIENCE_SLICE_RANGE",
                        "观众密度时间片的结束帧必须大于开始帧",
                        path,
                    )
                )
            if audience.density_level not in {"low", "medium", "high", "very_high"}:
                errors.append(
                    BusinessError(
                        "E053_AUDIENCE_LEVEL",
                        f"未知的观众密度等级: {audience.density_level}",
                        f"{path}.density_level",
                    )
                )
            expected_start = audience.end_frame
        if sorted_slices and expected_start != frame_count:
            errors.append(
                BusinessError(
                    "E054_AUDIENCE_SLICE_COVERAGE",
                    "观众密度时间片未覆盖完整逐帧区间",
                    "audience_slices",
                    {"expected_end_frame": frame_count, "actual_end_frame": expected_start},
                )
            )

    counts = Counter(error.code for error in errors)
    for code, count in sorted(counts.items()):
        if count > 1:
            # Keep all occurrences in the report; this marker makes batch errors
            # visible without mutating their individual paths.
            pass
    return errors
