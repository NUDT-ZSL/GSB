from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .geo import destination_point


def _terrain_height(azimuth_deg: float) -> int:
    angle = math.radians(azimuth_deg)
    value = (
        1540.0
        + 285.0 * math.sin(angle)
        + 145.0 * math.sin(3.0 * angle + 0.7)
        + 62.0 * math.sin(11.0 * angle + 0.2)
    )
    return int(round(value))


def _aspect(azimuth_deg: float) -> str:
    delta = (_terrain_height(azimuth_deg + 0.5) - _terrain_height(azimuth_deg - 0.5))
    if delta > 35:
        return "E"
    if delta < -35:
        return "W"
    return "N"


def _long_average(azimuth_deg: float) -> float:
    values = [
        _terrain_height(azimuth_deg + offset)
        for offset in range(-30, 31, 2)
    ]
    return sum(values) / len(values)


def _kind(azimuth_deg: float) -> str:
    difference = _terrain_height(azimuth_deg) - _long_average(azimuth_deg)
    if difference > 18:
        return "ridge"
    if difference < -18:
        return "valley"
    return "slope"


def build_demo_batch(
    task_count: int = 3,
    directions_per_task: int = 8,
    inject_anomalies: bool = False,
    seed: int = 7,
    width: int = 1600,
    height: int = 900,
) -> dict[str, Any]:
    task_count = max(1, min(12, int(task_count)))
    directions_per_task = max(1, min(36, int(directions_per_task)))
    tasks: list[dict[str, Any]] = []
    for task_index in range(task_count):
        base_lat = 29.40 + task_index * 0.035
        base_lon = 102.10 + task_index * 0.041
        observer = {
            "lat": base_lat,
            "lon": base_lon,
            "elevation_m": 2480.0 + task_index * 35.0,
        }
        rescue_bearing = (37.0 + task_index * 53.0 + seed * 3.0) % 360.0
        rescue_lat, rescue_lon = destination_point(
            base_lat, base_lon, rescue_bearing, 1850.0 + task_index * 260.0
        )
        segments: list[dict[str, Any]] = []
        for segment_index in range(12):
            start = segment_index * 30.0
            angles = [start + step * 0.5 for step in range(61)]
            segments.append(
                {
                    "segment_id": f"T{task_index + 1:02d}-{segment_index + 1:03d}",
                    "azimuth_start_deg": start,
                    "azimuth_end_deg": start + 30.0,
                    "heights_m": [_terrain_height(angle) for angle in angles],
                    "slope_aspects": [_aspect(angle) for angle in angles],
                    "pitch_min_deg": -12.0,
                    "pitch_max_deg": 32.0,
                }
            )

        landmarks: list[dict[str, Any]] = []
        for landmark_index in range(10):
            bearing = (18.0 + landmark_index * 36.0 + task_index * 9.0) % 360.0
            distance = 700.0 + landmark_index * 310.0
            lat, lon = destination_point(base_lat, base_lon, bearing, distance)
            visibility = (
                "主梁可见，轮廓清晰"
                if landmark_index % 4 != 2
                else "背坡遮挡，仅局部可见"
            )
            landmarks.append(
                {
                    "landmark_id": f"L{task_index + 1:02d}-{landmark_index + 1:02d}",
                    "name": f"地标{landmark_index + 1}",
                    "lat": lat,
                    "lon": lon,
                    "elevation_m": float(
                        _terrain_height(bearing) + (landmark_index % 3) * 25
                    ),
                    "visibility": visibility,
                }
            )

        directions: list[dict[str, Any]] = []
        step = 360.0 / directions_per_task
        for direction_index in range(directions_per_task):
            azimuth = (direction_index * step + task_index * 2.5) % 360.0
            text_parts: list[str] = []
            for relative in (-0.24, 0.0, 0.24):
                entry_angle = (azimuth + relative * 105.0) % 360.0
                kind = _kind(entry_angle)
                if kind == "ridge":
                    text_parts.append(f"方位角{entry_angle:.0f}度附近为连续山脊，岩壁裸露")
                elif kind == "valley":
                    text_parts.append(f"方位角{entry_angle:.0f}度附近为下切沟谷，灌丛密集")
                else:
                    text_parts.append(f"方位角{entry_angle:.0f}度附近为缓坡，碎石较多")
            direction = {
                "direction_id": f"M{task_index + 1:02d}-D{direction_index + 1:03d}",
                "azimuth_deg": azimuth,
                "pitch_deg": 3.0 + (direction_index % 4) * 2.0,
                "pitch_band": ["low", "mid", "high"][direction_index % 3],
                "environment_text": "；".join(text_parts),
                "captured_at": f"2026-12-12T0{task_index}:{direction_index:02d}:00Z",
                "crs": "WGS84",
                "frame": {
                    "width_px": width,
                    "height_px": height,
                    "horizontal_fov_deg": 105.0,
                },
            }
            directions.append(direction)

        if inject_anomalies and directions_per_task >= 8:
            landmarks[1]["visibility"] = ""
            directions[min(3, len(directions) - 1)]["pitch_deg"] = 58.0
            directions[0]["environment_text"] += "；画幅中央为低洼沟谷"
            directions[-1]["azimuth_deg"] = directions[-2]["azimuth_deg"]
            directions[4], directions[5] = directions[5], directions[4]

        tasks.append(
            {
                "task_id": f"RESCUE-{task_index + 1:03d}",
                "rescue": {
                    "summary": (
                        f"任务{task_index + 1}：两名登山者在主脊南侧岔沟失联，"
                        "最后呼救点位于沟谷交汇处，要求沿橙线脊位与蓝色沟谷对照行进。"
                    ),
                    "point": {
                        "lat": rescue_lat,
                        "lon": rescue_lon,
                        "elevation_m": 2260.0 + task_index * 25.0,
                    },
                },
                "observer": observer,
                "crs": "WGS84",
                "terrain": {
                    "version": f"dem-{task_index + 1:02d}-v2026.12",
                    "segments": segments,
                },
                "landmarks": {
                    "version": f"landmarks-{task_index + 1:02d}-v2026.12",
                    "items": landmarks,
                },
                "directions": directions,
            }
        )
    return {
        "schema_version": "1.0",
        "generated_at": "2026-12-12T00:00:00Z",
        "tasks": tasks,
    }


def write_demo_batch(
    path: str | Path,
    task_count: int = 3,
    directions_per_task: int = 8,
    inject_anomalies: bool = False,
    width: int = 1600,
    height: int = 900,
) -> dict[str, Any]:
    import json

    payload = build_demo_batch(
        task_count=task_count,
        directions_per_task=directions_per_task,
        inject_anomalies=inject_anomalies,
        width=width,
        height=height,
    )
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    return payload
