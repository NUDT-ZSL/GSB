"""Serialization, stable rounding, and fingerprints."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from typing import Any

from .models import (
    AudienceDensitySlice,
    ConflictDeclaration,
    DeviceCapability,
    LightingScene,
    ParadeProject,
    ResponseZone,
    RouteSegment,
    TriggerPoint,
)


def r6(value: float) -> float:
    rounded = round(float(value), 6)
    if abs(rounded) < 0.5e-6:
        return 0.0
    return rounded


def point_dict(point: tuple[float, float]) -> list[float]:
    return [r6(point[0]), r6(point[1])]


def _trigger_to_dict(trigger: TriggerPoint) -> dict[str, Any]:
    return {
        "id": trigger.id,
        "segment_id": trigger.segment_id,
        "at_mileage_m": r6(trigger.at_mileage_m),
        "local_mileage_m": r6(trigger.local_mileage_m),
        "window_before_m": r6(trigger.window_before_m),
        "window_after_m": r6(trigger.window_after_m),
        "trigger_type": trigger.trigger_type,
        "event_kind": trigger.event_kind,
        "priority": trigger.priority,
        "delay_frames": trigger.delay_frames,
        "duration_frames": trigger.duration_frames,
        "device_id": trigger.device_id,
        "audio_channels": trigger.audio_channels,
        "light_fixtures": trigger.light_fixtures,
        "lighting_scene_id": trigger.lighting_scene_id,
        "response_zone_id": trigger.response_zone_id,
        "label": trigger.label,
    }


def _zone_to_dict(zone: ResponseZone) -> dict[str, Any]:
    return {
        "id": zone.id,
        "segment_id": zone.segment_id,
        "local_anchor_mileage_m": r6(zone.local_anchor_mileage_m),
        "center_along_offset_m": r6(zone.center_along_offset_m),
        "center_lateral_offset_m": r6(zone.center_lateral_offset_m),
        "half_length_m": r6(zone.half_length_m),
        "half_width_m": r6(zone.half_width_m),
        "perception_radius_m": r6(zone.perception_radius_m),
        "min_coverage_ratio": r6(zone.min_coverage_ratio),
        "label": zone.label,
    }


def _scene_to_dict(scene: LightingScene) -> dict[str, Any]:
    return {
        "id": scene.id,
        "trigger_id": scene.trigger_id,
        "response_zone_id": scene.response_zone_id,
        "fixture_count": scene.fixture_count,
        "beam_angle_deg": r6(scene.beam_angle_deg),
        "install_height_m": r6(scene.install_height_m),
        "fixture_spacing_m": r6(scene.fixture_spacing_m),
        "along_offset_m": r6(scene.along_offset_m),
        "label": scene.label,
    }


def _device_to_dict(device: DeviceCapability) -> dict[str, Any]:
    return {
        "id": device.id,
        "label": device.label,
        "max_audio_channels": device.max_audio_channels,
        "max_light_fixtures": device.max_light_fixtures,
        "max_response_latency_frames": device.max_response_latency_frames,
    }


def _conflict_to_dict(conflict: ConflictDeclaration) -> dict[str, Any]:
    return {
        "id": conflict.id,
        "key": conflict.key,
        "trigger_ids": list(conflict.trigger_ids),
        "policy": conflict.policy,
        "winner_trigger_id": conflict.winner_trigger_id,
        "label": conflict.label,
    }


def _audience_to_dict(audience: AudienceDensitySlice) -> dict[str, Any]:
    return asdict(audience)


def project_to_dict(project: ParadeProject, include_fingerprint: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": project.schema_version,
        "seed": project.seed,
        "speed_m_per_frame": r6(project.speed_m_per_frame),
        "route_segments": [
            {
                "id": segment.id,
                "label": segment.label,
                "points": [point_dict(point) for point in segment.points],
            }
            for segment in project.route_segments
        ],
        "triggers": [_trigger_to_dict(trigger) for trigger in project.triggers],
        "devices": [_device_to_dict(device) for device in project.devices],
        "response_zones": [_zone_to_dict(zone) for zone in project.response_zones],
        "lighting_scenes": [_scene_to_dict(scene) for scene in project.lighting_scenes],
        "conflicts": [_conflict_to_dict(conflict) for conflict in project.conflicts],
        "audience_slices": [_audience_to_dict(audience) for audience in project.audience_slices],
    }
    if include_fingerprint:
        payload["fingerprint"] = project.fingerprint
    return payload


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def compute_project_fingerprint(project: ParadeProject) -> str:
    return sha256_json(project_to_dict(project, include_fingerprint=False))


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def finite(value: float) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))
