"""Fixed-seed generator for the deterministic training project.

The generator deliberately uses only NumPy's seeded generator plus closed-form
terrain terms. Running it twice with the same seed must produce byte-identical
JSON after :func:`diveplan.util.write_json`.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .util import round_value


DEFAULT_SEED = 20251130
SCHEMA_VERSION = "1.0"
GENERATOR_VERSION = "1.0"


def _terrain(seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    x = np.linspace(0.0, 160.0, 17)
    y = np.linspace(0.0, 140.0, 15)
    xx, yy = np.meshgrid(x, y)

    base = (
        15.2
        + 1.15 * np.sin(xx / 24.0 + 0.4)
        + 1.45 * np.cos(yy / 21.0 - 0.3)
        + 0.012 * xx
        + 0.010 * yy
    )
    trench = 9.5 * np.exp(-(((xx - 92.0) / 34.0) ** 2 + ((yy - 78.0) / 26.0) ** 2))
    knoll = 2.2 * np.exp(-(((xx - 42.0) / 20.0) ** 2 + ((yy - 45.0) / 18.0) ** 2))
    ripple = rng.normal(0.0, 0.16, size=xx.shape)
    depth = np.clip(base + trench - knoll + ripple, 8.0, 32.0)

    return {
        "grid": {
            "x_m": [round(float(v), 6) for v in x],
            "y_m": [round(float(v), 6) for v in y],
            "depth_m": [[round(float(v), 6) for v in row] for row in depth],
        },
        "interpolation": "bilinear",
        "max_depth_m": round(float(np.max(depth)), 6),
    }


def _route_segment(
    segment_id: str,
    name: str,
    start_s: float,
    end_s: float,
    points: list[tuple[float, float, float, float]],
) -> dict[str, Any]:
    samples = []
    for t_s, x_m, y_m, depth_m in points:
        samples.append(
            {
                "t_s": round(t_s, 6),
                "x_m": round(x_m, 6),
                "y_m": round(y_m, 6),
                "depth_m": round(depth_m, 6),
            }
        )
    return {
        "id": segment_id,
        "name": name,
        "start_s": round(start_s, 6),
        "end_s": round(end_s, 6),
        "samples": samples,
    }


def _action(
    action_id: str,
    segment_id: str,
    name: str,
    t_s: float,
    heading_deg: float,
    reference: tuple[float, float, float],
    min_visibility_m: float,
    max_reference_angle_deg: float = 100.0,
) -> dict[str, Any]:
    return {
        "id": action_id,
        "name": name,
        "segment_id": segment_id,
        "t_s": round(t_s, 6),
        "heading_deg": round(heading_deg, 6),
        "reference": {
            "x_m": round(reference[0], 6),
            "y_m": round(reference[1], 6),
            "depth_m": round(reference[2], 6),
        },
        "min_visibility_m": round(min_visibility_m, 6),
        "max_reference_angle_deg": round(max_reference_angle_deg, 6),
    }


def generate_project(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Return a complete deterministic project with embedded revisions."""
    terrain = _terrain(seed)

    water = {
        "background_ntu": 2.0,
        "clear_water_attenuation_per_m": 0.075,
        "turbidity_attenuation_per_ntu_per_m": 0.021,
        "depth_light_attenuation_per_m": 0.045,
        "reference_contrast": 1.0,
        "contrast_threshold": 0.02,
        "max_visual_distance_m": 40.0,
        "event_interval": "start_inclusive_end_exclusive",
        "grade_thresholds": [
            {"grade": "clear", "max_ntu": 4.0},
            {"grade": "slight", "max_ntu": 10.0},
            {"grade": "moderate", "max_ntu": 20.0},
            {"grade": "high", "max_ntu": 35.0},
            {"grade": "severe", "max_ntu": None},
        ],
        "visibility_bands": [
            {"band": "excellent", "min_m": 18.0},
            {"band": "good", "min_m": 12.0},
            {"band": "fair", "min_m": 6.0},
            {"band": "poor", "min_m": 2.0},
            {"band": "near_zero", "min_m": 0.0},
        ],
    }

    turbidity = {
        "zones": [
            {
                "id": "TZ_SHALLOW",
                "name": "浅水扰动区",
                "x_min_m": 0.0,
                "x_max_m": 160.0,
                "y_min_m": 0.0,
                "y_max_m": 140.0,
                "depth_min_m": 0.0,
                "depth_max_m": 8.0,
                "base_ntu": 1.5,
                "vertical_gradient_ntu_per_m": 0.80,
                "lateral_gradient_ntu_per_m": 0.0,
            },
            {
                "id": "TZ_MID",
                "name": "中层悬浮带",
                "x_min_m": 35.0,
                "x_max_m": 95.0,
                "y_min_m": 55.0,
                "y_max_m": 105.0,
                "depth_min_m": 9.0,
                "depth_max_m": 18.0,
                "base_ntu": 7.0,
                "vertical_gradient_ntu_per_m": 1.80,
                "lateral_gradient_ntu_per_m": 0.08,
            },
            {
                "id": "TZ_DEEP",
                "name": "深槽浑浊带",
                "x_min_m": 65.0,
                "x_max_m": 125.0,
                "y_min_m": 45.0,
                "y_max_m": 95.0,
                "depth_min_m": 19.0,
                "depth_max_m": 29.0,
                "base_ntu": 18.0,
                "vertical_gradient_ntu_per_m": 1.20,
                "lateral_gradient_ntu_per_m": 0.12,
            },
            {
                "id": "TZ_TRENCH",
                "name": "槽底翻涌区",
                "x_min_m": 60.0,
                "x_max_m": 120.0,
                "y_min_m": 65.0,
                "y_max_m": 100.0,
                "depth_min_m": 20.0,
                "depth_max_m": 29.0,
                "base_ntu": 5.0,
                "vertical_gradient_ntu_per_m": 0.60,
                "lateral_gradient_ntu_per_m": 0.0,
            },
        ]
    }

    events = [
        {
            "id": "EV_MID_IN",
            "zone_id": "TZ_MID",
            "start_s": 180.0,
            "end_s": 300.0,
            "delta_ntu": 5.0,
            "scale": 1.0,
            "note": "中层悬浮带短时增浑",
        },
        {
            "id": "EV_DEEP_A",
            "zone_id": "TZ_DEEP",
            "start_s": 240.0,
            "end_s": 360.0,
            "delta_ntu": 10.0,
            "scale": 1.0,
            "note": "深槽第一股翻涌，结束时刻按右开区间失效",
        },
        {
            "id": "EV_DEEP_B",
            "zone_id": "TZ_DEEP",
            "start_s": 420.0,
            "end_s": 480.0,
            "delta_ntu": 9.0,
            "scale": 1.0,
            "note": "深槽第二股翻涌，开始时刻按左闭区间生效",
        },
        {
            "id": "EV_MID_OUT",
            "zone_id": "TZ_MID",
            "start_s": 600.0,
            "end_s": 720.0,
            "delta_ntu": 4.0,
            "scale": 1.0,
            "note": "返航段浅层二次增浑",
        },
    ]

    route_segments = [
        _route_segment(
            "S1",
            "入水与下潜",
            0.0,
            180.0,
            [
                (0.0, 10.0, 70.0, 0.0),
                (60.0, 22.0, 72.0, 3.0),
                (120.0, 34.0, 74.0, 8.0),
                (180.0, 40.0, 75.0, 12.0),
            ],
        ),
        _route_segment(
            "S2",
            "深槽动作训练",
            180.0,
            420.0,
            [
                (180.0, 40.0, 75.0, 12.0),
                (240.0, 48.0, 77.0, 14.0),
                (300.0, 60.0, 80.0, 17.0),
                (360.0, 70.0, 82.5, 19.5),
                (420.0, 80.0, 85.0, 22.0),
            ],
        ),
        _route_segment(
            "S3",
            "转向与上升",
            420.0,
            600.0,
            [
                (420.0, 80.0, 85.0, 22.0),
                (480.0, 88.0, 78.0, 20.0),
                (540.0, 98.0, 68.0, 15.5),
                (600.0, 110.0, 60.0, 12.0),
            ],
        ),
        _route_segment(
            "S4",
            "返航与安全停留",
            600.0,
            900.0,
            [
                (600.0, 110.0, 60.0, 12.0),
                (680.0, 100.0, 56.0, 9.0),
                (760.0, 88.0, 52.0, 6.5),
                (840.0, 76.0, 50.0, 5.0),
                (900.0, 70.0, 50.0, 5.0),
            ],
        ),
    ]

    actions = [
        _action("A1", "S1", "浮力控制参照", 120.0, 0.0, (38.0, 74.0, 8.3), 10.0),
        _action("A2", "S1", "背向参照辨识", 180.0, 180.0, (44.0, 75.0, 12.0), 9.0),
        _action("A3", "S2", "中性浮力悬停", 300.0, 45.0, (64.0, 84.0, 17.5), 12.0),
        _action("A4", "S2", "深槽导航转向", 400.0, 20.0, (70.0, 80.0, 21.0), 14.0),
        _action("A5", "S2", "边界时刻参照", 360.0, 0.0, (74.0, 82.5, 19.5), 10.0),
        _action("A6", "S3", "上升前姿态确认", 420.0, 60.0, (85.0, 90.0, 22.5), 12.0),
        _action("A7", "S3", "脱离浑浊带参照", 560.0, 90.0, (102.0, 70.3, 14.3), 8.0),
        _action("A8", "S4", "返航方位参照", 600.0, 0.0, (114.0, 60.0, 12.0), 10.0),
        _action("A9", "S4", "安全停留参照", 780.0, 180.0, (81.0, 51.5, 6.0), 8.0),
        _action("A10", "S4", "出水前确认", 900.0, 270.0, (70.0, 46.0, 5.0), 8.0),
    ]

    revisions = [
        {
            "id": "R1",
            "type": "route_segment",
            "target_id": "S2",
            "path": "samples.2.depth_m",
            "value": 19.0,
            "note": "教练把 S2 的 t=300s 采样点加深到 19.0m",
        },
        {
            "id": "R2",
            "type": "turbidity_param",
            "target_id": "TZ_DEEP",
            "path": "base_ntu",
            "value": 26.0,
            "note": "深槽浑浊带本底由 18 NTU 调到 26 NTU",
        },
        {
            "id": "R3",
            "type": "action_threshold",
            "target_id": "A8",
            "path": "min_visibility_m",
            "value": 32.0,
            "note": "返航方位参照的最低能见度由 10m 提到 32m",
        },
        {
            "id": "R4",
            "type": "turbidity_event",
            "target_id": "EV_DEEP_B",
            "path": "delta_ntu",
            "value": 0.0,
            "note": "取消第二股深槽翻涌的额外增浑",
        },
    ]

    project = {
        "schema_version": SCHEMA_VERSION,
        "project_id": f"dive-training-{seed}",
        "seed": seed,
        "generator": {
            "name": "diveplan.generate",
            "version": GENERATOR_VERSION,
            "seed": seed,
        },
        "training": {
            "max_depth_m": 26.0,
            "sampling_interval_s": 5.0,
            "time_origin_s": 0.0,
        },
        "terrain": terrain,
        "water": water,
        "turbidity": turbidity,
        "events": events,
        "route": {"segments": route_segments},
        "actions": actions,
        "cause_rules": {
            "turbidity_min_ntu": 25.0,
            "depth_min_m": 20.0,
            "heading_min_deg": 110.0,
            "secondary_share_min": 0.15,
        },
        "revisions": revisions,
    }
    return round_value(project)


def generate_revisions(project: dict[str, Any]) -> list[dict[str, Any]]:
    return list(project["revisions"])
