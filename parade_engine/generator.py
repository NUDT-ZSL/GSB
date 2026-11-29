"""Deterministic, fixed-seed parade project generation."""

from __future__ import annotations

import math
import random

from .geometry import polyline_length
from .models import (
    AudienceDensitySlice,
    ConflictDeclaration,
    DeviceCapability,
    LightingScene,
    ParadeProject,
    ResponseZone,
    RouteSegment,
    TRIGGER_EVENT_KINDS,
    TriggerPoint,
)
from .utils import compute_project_fingerprint, r6


_BASE_ROUTE = [
    (2.0, 2.0),
    (18.0, 3.0),
    (36.0, 3.0),
    (52.0, 8.0),
    (68.0, 11.0),
    (84.0, 9.0),
    (101.0, 14.0),
    (116.0, 18.0),
    (132.0, 16.0),
    (148.0, 21.0),
    (163.0, 18.0),
    (179.0, 22.0),
    (194.0, 19.0),
]

_SEGMENT_SLICES = (
    ("seg-01", 0, 3, "林荫大道"),
    ("seg-02", 3, 6, "湖畔弯道"),
    ("seg-03", 6, 9, "城堡前庭"),
    ("seg-04", 9, 12, "星光广场"),
)


def _route_segments(rng: random.Random, seed: int) -> list[RouteSegment]:
    points = [list(point) for point in _BASE_ROUTE]
    for index in range(1, len(points) - 1):
        # Keep the demo recognizable while making the route seed-sensitive.
        amplitude = 0.55 if seed % 3 else 0.35
        points[index][0] += rng.uniform(-amplitude, amplitude)
        points[index][1] += rng.uniform(-amplitude, amplitude)
    segments: list[RouteSegment] = []
    for segment_id, start, end, label in _SEGMENT_SLICES:
        segment_points = [
            (round(points[index][0], 9), round(points[index][1], 9))
            for index in range(start, end + 1)
        ]
        segments.append(RouteSegment(id=segment_id, points=segment_points, label=label))
    return segments


def _segment_layout(segments: list[RouteSegment]) -> tuple[dict[str, dict[str, float]], float]:
    layout: dict[str, dict[str, float]] = {}
    cursor = 0.0
    for segment in segments:
        length = polyline_length(segment.points)
        layout[segment.id] = {
            "start": cursor,
            "end": cursor + length,
            "length": length,
        }
        cursor += length
    return layout, cursor


def generate_project(seed: int = 42) -> ParadeProject:
    rng = random.Random(seed)
    segments = _route_segments(rng, seed)
    layout, total_length = _segment_layout(segments)
    boundary_frame = 37
    speed = layout["seg-01"]["length"] / boundary_frame

    device_caps = [
        DeviceCapability(
            "dev-audio",
            "主扩声与车载音响",
            5 + (seed % 2),
            0,
            2 + (seed % 2),
        ),
        DeviceCapability("dev-light", "主灯组与染色灯", 0, 3, 2),
        DeviceCapability("dev-interact", "互动感应与近场灯", 2, 2, 3),
    ]

    zones = [
        ResponseZone(
            id="rz-01",
            segment_id="seg-01",
            local_anchor_mileage_m=layout["seg-01"]["length"] * 0.62,
            center_along_offset_m=0.0,
            center_lateral_offset_m=1.0,
            half_length_m=4.0,
            half_width_m=3.0,
            perception_radius_m=4.5,
            min_coverage_ratio=0.20,
            label="林荫大道挥手响应区",
        ),
        ResponseZone(
            id="rz-02",
            segment_id="seg-02",
            local_anchor_mileage_m=layout["seg-02"]["length"] * 0.52,
            center_along_offset_m=0.0,
            center_lateral_offset_m=0.0,
            half_length_m=4.0,
            half_width_m=3.2,
            perception_radius_m=4.5,
            min_coverage_ratio=0.25,
            label="湖畔弯道挥手响应区",
        ),
        ResponseZone(
            id="rz-03",
            segment_id="seg-03",
            local_anchor_mileage_m=layout["seg-03"]["length"] * 0.48,
            center_along_offset_m=0.0,
            center_lateral_offset_m=11.0,
            half_length_m=4.0,
            half_width_m=3.0,
            perception_radius_m=4.5,
            min_coverage_ratio=0.20,
            label="城堡前庭偏移响应区",
        ),
        ResponseZone(
            id="rz-04",
            segment_id="seg-04",
            local_anchor_mileage_m=layout["seg-04"]["length"] * 0.58,
            center_along_offset_m=0.0,
            center_lateral_offset_m=0.0,
            half_length_m=4.0,
            half_width_m=3.0,
            perception_radius_m=4.5,
            min_coverage_ratio=0.20,
            label="星光广场挥手响应区",
        ),
    ]

    scenes = [
        LightingScene(
            id="ls-01-wide",
            trigger_id="trg-02-light",
            response_zone_id="rz-01",
            fixture_count=4,
            beam_angle_deg=70.0,
            install_height_m=5.5,
            fixture_spacing_m=2.2,
            along_offset_m=0.0,
            label="林荫大道宽幅灯墙",
        ),
        LightingScene(
            id="ls-01-interaction",
            trigger_id="trg-03-interaction",
            response_zone_id="rz-01",
            fixture_count=4,
            beam_angle_deg=60.0,
            install_height_m=5.0,
            fixture_spacing_m=2.0,
            along_offset_m=0.0,
            label="林荫大道互动灯组",
        ),
        LightingScene(
            id="ls-02-narrow",
            trigger_id="trg-05-light",
            response_zone_id="rz-02",
            fixture_count=1,
            beam_angle_deg=24.0,
            install_height_m=2.0,
            fixture_spacing_m=0.0,
            along_offset_m=0.0,
            label="湖畔弯道窄角投射",
        ),
        LightingScene(
            id="ls-03-wide",
            trigger_id="trg-09-interaction",
            response_zone_id="rz-03",
            fixture_count=3,
            beam_angle_deg=75.0,
            install_height_m=5.5,
            fixture_spacing_m=2.4,
            along_offset_m=0.0,
            label="城堡前庭广角灯组",
        ),
        LightingScene(
            id="ls-04-good",
            trigger_id="trg-13-interaction",
            response_zone_id="rz-04",
            fixture_count=3,
            beam_angle_deg=70.0,
            install_height_m=5.2,
            fixture_spacing_m=2.2,
            along_offset_m=0.0,
            label="星光广场全覆盖灯组",
        ),
    ]

    def trigger(
        trigger_id: str,
        segment_id: str,
        fraction: float,
        trigger_type: str,
        priority: int,
        delay_frames: int,
        duration_frames: int,
        device_id: str,
        audio_channels: int,
        light_fixtures: int,
        scene_id: str | None,
        zone_id: str | None,
        label: str,
        at_local: float | None = None,
    ) -> TriggerPoint:
        local = at_local
        if local is None:
            local = layout[segment_id]["length"] * fraction
        return TriggerPoint(
            id=trigger_id,
            segment_id=segment_id,
            at_mileage_m=layout[segment_id]["start"] + local,
            local_mileage_m=local,
            window_before_m=rng.uniform(0.65, 1.05),
            window_after_m=rng.uniform(1.05, 1.55),
            trigger_type=trigger_type,
            event_kind=TRIGGER_EVENT_KINDS[trigger_type],
            priority=priority,
            delay_frames=delay_frames,
            duration_frames=duration_frames,
            device_id=device_id,
            audio_channels=audio_channels,
            light_fixtures=light_fixtures,
            lighting_scene_id=scene_id,
            response_zone_id=zone_id,
            label=label,
        )

    s1_show = layout["seg-01"]["length"] * 0.30
    s1_interaction = layout["seg-01"]["length"] * 0.62
    triggers = [
        trigger(
            "trg-01-music", "seg-01", 0.30, "music", 5, 0, 9,
            "dev-audio", 4, 0, None, None, "林荫大道定点音乐", at_local=s1_show,
        ),
        trigger(
            "trg-02-light", "seg-01", 0.30, "lighting", 3, 0, 12,
            "dev-light", 0, 4, "ls-01-wide", "rz-01", "林荫大道灯墙场景",
            at_local=s1_show,
        ),
        trigger(
            "trg-03-interaction", "seg-01", 0.62, "interaction", 4, 1, 9,
            "dev-interact", 1, 2, "ls-01-interaction", "rz-01", "林荫大道挥手互动",
            at_local=s1_interaction,
        ),
        trigger(
            "trg-04-announce", "seg-01", 0.62, "announcement", 7, 0, 7,
            "dev-audio", 2, 0, None, None, "林荫大道高优先级播报",
            at_local=s1_interaction,
        ),
        trigger(
            "trg-05-light", "seg-02", 0.22, "lighting", 4, 3, 10,
            "dev-light", 0, 1, "ls-02-narrow", "rz-02", "湖畔弯道窄角灯",
        ),
        trigger(
            "trg-06-interaction", "seg-02", 0.52, "interaction", 5, 0, 10,
            "dev-interact", 2, 1, "ls-02-narrow", "rz-02", "湖畔弯道挥手互动",
        ),
        trigger(
            "trg-07-music", "seg-02", 0.52, "music", 4, 4, 7,
            "dev-audio", 3, 0, None, None, "湖畔弯道延迟音乐",
        ),
        trigger(
            "trg-08-light", "seg-03", 0.25, "lighting", 4, 0, 12,
            "dev-light", 0, 3, "ls-03-wide", "rz-03", "城堡前庭灯墙",
        ),
        trigger(
            "trg-09-interaction", "seg-03", 0.48, "interaction", 3, 0, 10,
            "dev-interact", 1, 2, "ls-03-wide", "rz-03", "城堡前庭挥手互动",
        ),
        trigger(
            "trg-10-announce", "seg-03", 0.70, "announcement", 6, 5, 6,
            "dev-audio", 5, 0, None, None, "城堡前庭慢响应播报",
        ),
        trigger(
            "trg-11-light", "seg-04", 0.30, "lighting", 4, 1, 10,
            "dev-light", 0, 2, "ls-04-good", "rz-04", "星光广场铺光灯",
        ),
        trigger(
            "trg-12-music", "seg-04", 0.30, "music", 5, 0, 8,
            "dev-audio", 3, 0, None, None, "星光广场定点音乐",
        ),
        trigger(
            "trg-13-interaction", "seg-04", 0.58, "interaction", 5, 0, 10,
            "dev-interact", 1, 2, "ls-04-good", "rz-04", "星光广场挥手互动",
        ),
        trigger(
            "trg-14-announce", "seg-04", 0.78, "announcement", 6, 1, 5,
            "dev-audio", 7, 0, None, None, "星光广场超通道收尾播报",
        ),
        trigger(
            "trg-15-light", "seg-04", 0.78, "lighting", 3, 0, 6,
            "dev-light", 0, 3, "ls-04-good", "rz-04", "星光广场满配灯组",
        ),
    ]

    conflicts = [
        ConflictDeclaration(
            id="cf-01",
            key="CK-S1-MUSIC-LIGHT",
            trigger_ids=("trg-01-music", "trg-02-light"),
            policy="explicit_winner",
            winner_trigger_id="trg-02-light",
            label="林荫大道音乐与灯墙互斥，灯墙优先",
        ),
        ConflictDeclaration(
            id="cf-02",
            key="CK-S1-INTERACTION-ANNOUNCE",
            trigger_ids=("trg-03-interaction", "trg-04-announce"),
            policy="higher_priority",
            winner_trigger_id=None,
            label="挥手互动与安全播报互斥，高优先级获胜",
        ),
    ]

    frame_count = int(math.ceil(total_length / speed)) + 1
    audience_slices = _audience_slices(rng, frame_count, seed)
    project = ParadeProject(
        schema_version="1.0",
        seed=seed,
        speed_m_per_frame=speed,
        route_segments=segments,
        triggers=triggers,
        devices=device_caps,
        response_zones=zones,
        lighting_scenes=scenes,
        conflicts=conflicts,
        audience_slices=audience_slices,
    )
    project.fingerprint = compute_project_fingerprint(project)
    return project


def _audience_slices(
    rng: random.Random,
    frame_count: int,
    seed: int,
) -> list[AudienceDensitySlice]:
    proportions = (0.0, 0.16, 0.34, 0.54, 0.74, 0.90, 1.0)
    levels = ("low", "medium", "high", "very_high", "high", "medium")
    boundaries = []
    for proportion in proportions:
        boundary = int(round(frame_count * proportion))
        boundaries.append(boundary)
    boundaries[0] = 0
    boundaries[-1] = frame_count
    for index in range(1, len(boundaries)):
        if boundaries[index] <= boundaries[index - 1]:
            boundaries[index] = min(frame_count, boundaries[index - 1] + 1)
    slices: list[AudienceDensitySlice] = []
    for index in range(len(levels)):
        start = boundaries[index]
        end = boundaries[index + 1]
        if start >= end:
            continue
        base_people = {
            "low": 80,
            "medium": 180,
            "high": 330,
            "very_high": 480,
        }[levels[index]]
        people = base_people + rng.randint(-18, 24) + (seed % 7)
        slices.append(
            AudienceDensitySlice(
                id=f"aud-{len(slices) + 1:02d}",
                start_frame=start,
                end_frame=end,
                density_level=levels[index],
                estimated_people=max(20, people),
            )
        )
    return slices


def route_layout(project: ParadeProject) -> tuple[dict[str, dict[str, float]], float]:
    layout: dict[str, dict[str, float]] = {}
    cursor = 0.0
    for segment in project.route_segments:
        length = polyline_length(segment.points)
        layout[segment.id] = {
            "start": cursor,
            "end": cursor + length,
            "length": length,
            "index": float(len(layout)),
        }
        cursor += length
    return layout, cursor


def project_frame_count(project: ParadeProject) -> int:
    _, total = route_layout(project)
    return int(math.ceil(total / project.speed_m_per_frame)) + 1
