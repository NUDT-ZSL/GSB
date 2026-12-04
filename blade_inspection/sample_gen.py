from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .util import digest_json, write_json

REGIONS = [
    {"region": "root", "x_range": [0.0, 1.6]},
    {"region": "main", "x_range": [1.6, 6.6]},
    {"region": "tip", "x_range": [6.6, 8.0]},
]

ROOT_RADIUS = 0.65
CYLINDER_END = 1.6
TURN_ANGLE = math.radians(50.0)


def _region_for_x(x: float) -> str:
    for item in REGIONS:
        if item["x_range"][0] <= x < item["x_range"][1]:
            return str(item["region"])
    return "tip"


def _blade_width(s: float) -> float:
    if s <= CYLINDER_END:
        return ROOT_RADIUS
    t = (s - CYLINDER_END) / (8.0 - CYLINDER_END)
    return ROOT_RADIUS - 0.36 * (max(0.0, t) ** 0.82)


def _surface_point(s: float, u: float) -> np.ndarray:
    width = _blade_width(s)
    y = width * u
    if s <= CYLINDER_END:
        z = math.sqrt(max(0.0, ROOT_RADIUS**2 - y**2))
    else:
        blade_z = 0.15 * width * math.sqrt(max(0.0, 1.0 - u * u))
        blade_z += 0.018 * width * u
        blend = min(1.0, (s - CYLINDER_END) / 0.62)
        root_z = math.sqrt(max(0.0, ROOT_RADIUS**2 - y**2))
        z = (1.0 - blend) * root_z + blend * blade_z
    return np.array([s, y, z], dtype=float)


def _cylinder_path_point(s: float, phi: float) -> np.ndarray:
    return np.array(
        [s, ROOT_RADIUS * math.sin(phi), ROOT_RADIUS * math.cos(phi)],
        dtype=float,
    )


_SECTIONS = [
    0.0,
    0.1,
    0.2,
    0.3,
    0.4,
    0.5,
    0.6,
    0.7,
    0.8,
    0.9,
    1.0,
    1.1,
    1.2,
    1.3,
    1.4,
    1.5,
    1.6,
    1.8,
    2.05,
    2.35,
    2.7,
    3.1,
    3.5,
    3.9,
    4.3,
    4.7,
    5.1,
    5.5,
    5.9,
    6.3,
    6.6,
    7.0,
    7.4,
    7.7,
    8.0,
]

_CHORD = [-1.0, -0.8333, -0.6667, -0.5, -0.3333, -0.1667, 0.0,
          0.1667, 0.3333, 0.5, 0.6667, 0.8333, 1.0]


def _build_mesh(seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    vertices: list[list[float]] = []
    params: list[list[float]] = []
    vertex_regions: list[str] = []
    for s in _SECTIONS:
        for u in _CHORD:
            point = _surface_point(float(s), float(u))
            # A tiny deterministic surface texture keeps nearest-triangle
            # projection away from exact tie cases without changing the truth.
            point[2] += 0.0008 * float(rng.normal())
            vertices.append([float(value) for value in point])
            params.append([float(s), float(u)])
            vertex_regions.append(_region_for_x(float(s)))

    triangles: list[list[int]] = []
    nu = len(_CHORD)
    for i in range(len(_SECTIONS) - 1):
        for j in range(nu - 1):
            a = i * nu + j
            b = (i + 1) * nu + j
            c = i * nu + j + 1
            d = (i + 1) * nu + j + 1
            triangles.append([a, b, c])
            triangles.append([b, d, c])

    return {
        "vertices": vertices,
        "triangles": triangles,
        "parameters": {
            "span": 8.0,
            "root_radius": ROOT_RADIUS,
            "cylinder_range": [0.0, CYLINDER_END],
            "chord_samples": len(_CHORD),
            "section_samples": len(_SECTIONS),
            "seed": seed,
        },
        "regions": REGIONS,
        "vertex_region": vertex_regions,
        "vertex_param": params,
    }


_REGION_DEFAULT_PARAMS = {
    "root": {
        "bend": 0.0,
        "twist": 0.0,
        "ripple": 0.0,
        "fold": 0.0,
        "fold_s": 0.8,
        "fold_width": 0.4,
        "sweep": 0.0,
        "phase": 0.0,
    },
    "main": {
        "bend": 0.21,
        "twist": 0.14,
        "ripple": 0.032,
        "fold": 0.16,
        "fold_s": 4.30,
        "fold_width": 0.34,
        "sweep": 0.045,
        "phase": 0.35,
    },
    "tip": {
        "bend": 0.08,
        "twist": 0.06,
        "ripple": 0.018,
        "fold": 0.035,
        "fold_s": 7.25,
        "fold_width": 0.30,
        "sweep": 0.025,
        "phase": 0.65,
    },
}


def _deformation_model(scenario: str) -> dict[str, Any]:
    scale = 1.0
    if scenario == "smooth":
        scale = 0.28
    elif scenario == "severe":
        scale = 2.25
    regions = {}
    for name, values in _REGION_DEFAULT_PARAMS.items():
        copied = dict(values)
        if name == "root":
            scale_for_region = 0.0
        elif scenario == "smooth":
            scale_for_region = scale
        else:
            scale_for_region = scale
        for key in ("bend", "twist", "ripple", "fold", "sweep"):
            copied[key] = float(copied[key]) * scale_for_region
        regions[name] = copied
    return {
        "version": 1,
        "scenario": scenario,
        "regions": regions,
    }


def _compute_displacements(
    mesh: dict[str, Any], model: dict[str, Any]
) -> tuple[np.ndarray, list[str]]:
    vertices = np.asarray(mesh["vertices"], dtype=float)
    params = np.asarray(mesh["vertex_param"], dtype=float)
    regions = model["regions"]
    region_ranges = {
        item["region"]: tuple(float(v) for v in item["x_range"])
        for item in mesh["regions"]
    }
    out = np.zeros_like(vertices)
    vertex_region: list[str] = []
    for index, ((s, u), point) in enumerate(zip(params, vertices)):
        region = _region_for_x(float(s))
        vertices_region = vertex_region
        vertices_region.append(region)
        p = regions[region]
        x0, x1 = region_ranges[region]
        t = max(0.0, min(1.0, (float(s) - x0) / max(1e-9, x1 - x0)))
        fold = math.exp(-((float(s) - float(p["fold_s"])) / max(1e-9, float(p["fold_width"]))) ** 2)
        dz = (
            float(p["bend"]) * (t**1.8)
            + float(p["ripple"]) * math.sin(2.0 * math.pi * t + float(p["phase"])) * math.cos(math.pi * u / 2.0)
            + float(p["fold"]) * fold * math.cos(2.0 * math.pi * u)
        )
        dy = float(p["twist"]) * math.sin(math.pi * t) * u + float(p["sweep"]) * t
        dx = -0.028 * float(p["fold"]) * fold * math.sin(math.pi * u)
        if region == "root":
            out[index] = [0.0, 0.0, 0.0]
        else:
            # Magnitude limiting keeps the simplified surface usable while
            # allowing a strongly folded, high-curvature test case.
            out[index] = [dx, dy, dz]
    return out, vertex_region


def _trajectory(scenario: str) -> tuple[list[dict[str, Any]], list[list[int]]]:
    root_points = [
        _cylinder_path_point(0.18, 0.0),
        _cylinder_path_point(0.88, 0.0),
    ]
    for step in (0.13, 0.26, 0.39):
        phi = step * math.sin(TURN_ANGLE) / ROOT_RADIUS
        x = 0.88 + step * math.cos(TURN_ANGLE)
        root_points.append(_cylinder_path_point(x, phi))

    if scenario == "smooth":
        surface_params = [
            (2.05, -0.04),
            (2.55, 0.12),
            (3.10, -0.08),
            (3.65, 0.16),
            (4.20, -0.04),
            (4.75, 0.10),
            (5.25, -0.08),
            (5.80, 0.08),
            (6.35, -0.02),
            (6.90, 0.05),
            (7.45, -0.03),
            (7.88, 0.0),
        ]
    else:
        surface_params = [
            (2.02, -0.10),
            (2.58, 0.25),
            (3.12, -0.25),
            (3.64, 0.36),
            (4.10, -0.20),
            (4.38, 0.43),
            (4.30, -0.38),
            (4.70, 0.10),
            (5.15, -0.28),
            (5.60, 0.20),
            (6.15, -0.10),
            (6.55, 0.05),
            (7.00, 0.12),
            (7.45, -0.08),
            (7.85, 0.0),
        ]

    points: list[dict[str, Any]] = []
    for position in root_points:
        region = _region_for_x(float(position[0]))
        points.append(
            {
                "index": len(points),
                "position": [float(v) for v in position],
                "region": region,
                "surface": "cylinder",
            }
        )
    for s, u in surface_params:
        position = _surface_point(float(s), float(u))
        points.append(
            {
                "index": len(points),
                "position": [float(v) for v in position],
                "region": _region_for_x(float(s)),
                "surface": "blade",
                "param": {"s": float(s), "u": float(u)},
            }
        )
    connections = [[index, index + 1] for index in range(len(points) - 1)]
    return points, connections


def _width_profiles(scenario: str, segment_count: int) -> list[dict[str, Any]]:
    profiles = []
    for index in range(segment_count):
        start = 1.0
        end = 1.0
        if index <= 4:
            start = 1.0
            end = 1.0
        elif scenario != "smooth":
            # A deliberate abrupt regeneration-width change and a low
            # coverage segment are fixed critical fixtures for regression tests.
            if index == 9:
                start, end = 1.00, 1.17
            elif index == 10:
                start, end = 1.17, 1.13
            elif index == 11:
                start, end = 1.13, 0.96
            elif index == 12:
                start, end = 0.55, 0.70
            elif index == 13:
                start, end = 1.18, 1.06
            else:
                start = 0.92 + 0.04 * math.sin(index * 0.8)
                end = 0.92 + 0.04 * math.sin((index + 1) * 0.8)
        else:
            start = 0.985 + 0.01 * math.sin(index * 0.5)
            end = 0.985 + 0.01 * math.sin((index + 1) * 0.5)
        profiles.append(
            {
                "segment_index": index,
                "start_scale": float(start),
                "end_scale": float(end),
            }
        )
    return profiles


def _cylinder_truth(points: list[dict[str, Any]], layers: list[dict[str, Any]]) -> dict[str, Any]:
    normal = np.array([0.0, 0.0, 1.0], dtype=float)
    t_in = np.array([1.0, 0.0, 0.0], dtype=float)
    t_out = np.array(
        [math.cos(TURN_ANGLE), math.sin(TURN_ANGLE), 0.0], dtype=float
    )
    b_in = np.cross(normal, t_in)
    b_out = np.cross(normal, t_out)
    r_in = -b_in
    r_out = -b_out
    miter_dir = r_in + r_out
    miter_dir /= np.linalg.norm(miter_dir)
    cos_half_turn = float(np.dot(miter_dir, r_in))
    miter_ratio = 1.0 / cos_half_turn
    widths = []
    for path_index in (0, 1, 2, 3):
        for layer in layers:
            widths.append(
                {
                    "path_point_index": path_index,
                    "layer_id": layer["layer_id"],
                    "design_half_width": layer["half_width"],
                    "analytic_width": float(2.0 * layer["half_width"]),
                    "radius": ROOT_RADIUS,
                }
            )
    joins = []
    for path_point_index, turn in ((1, TURN_ANGLE), (2, 0.0), (3, 0.0)):
        ratio = miter_ratio if path_point_index == 1 else 1.0
        for layer in layers:
            joins.append(
                {
                    "path_point_index": path_point_index,
                    "layer_id": layer["layer_id"],
                    "outer_side": "right" if path_point_index == 1 else None,
                    "turn_angle_rad": float(turn),
                    "miter_ratio": float(ratio),
                    "analytic_miter_amount": float(layer["half_width"] * ratio),
                }
            )
    return {
        "schema": "cylinder_surface_v1",
        "axis": "x",
        "radius": ROOT_RADIUS,
        "cylinder_range": [0.0, CYLINDER_END],
        "path_point_positions": {
            str(index): points[index]["position"] for index in (0, 1, 2, 3)
        },
        "turn_angle_rad": float(TURN_ANGLE),
        "analytic_widths": widths,
        "analytic_joins": joins,
    }


def generate_sample(
    *,
    seed: int = 42,
    scenario: str = "critical",
) -> dict[str, Any]:
    if scenario not in {"critical", "severe", "smooth"}:
        raise ValueError(f"unknown scenario: {scenario}")
    mesh = _build_mesh(seed)
    model = _deformation_model(scenario)
    displacements, vertex_regions = _compute_displacements(mesh, model)
    points, connections = _trajectory(scenario)
    layers = [
        {
            "layer_id": "outer",
            "half_width": 0.145,
            "design_width": 0.290,
            "color": "#22d3ee",
            "opacity": 0.72,
        },
        {
            "layer_id": "middle",
            "half_width": 0.105,
            "design_width": 0.210,
            "color": "#facc15",
            "opacity": 0.72,
        },
        {
            "layer_id": "inner",
            "half_width": 0.070,
            "design_width": 0.140,
            "color": "#fb7185",
            "opacity": 0.72,
        },
    ]
    profiles = _width_profiles(scenario, len(connections))
    sample = {
        "schema_version": "1.0",
        "sample_id": f"blade-seed-{seed}-{scenario}",
        "seed": seed,
        "scenario": scenario,
        "mesh": mesh,
        "deformation": {
            "model": model,
            "vertex_displacements": [[float(v) for v in row] for row in displacements],
            "vertex_region": vertex_regions,
        },
        "path": {
            "points": points,
            "connections": connections,
            "arc_parameterization": "chord_length_on_deformed_surface",
        },
        "stroke": {
            "layers": layers,
            "corner_join_rule": {
                "type": "miter",
                "miter_limit": 2.0,
                "fallback": "bevel",
                "inner_join": "trim",
                "round_segments": 6,
            },
            "width_profile": {"segments": profiles},
            "detection": {
                "width_jump_threshold": 0.025,
                "coverage_min_ratio": 0.65,
                "self_intersection_tolerance": 0.0035,
            },
            "analysis": {
                "region_deviation_threshold": 0.020,
                "projection_tolerance_ratio": 0.08,
            },
        },
        "cylinder_truth": _cylinder_truth(points, layers),
    }
    sample["sample_digest"] = digest_json(
        {key: value for key, value in sample.items() if key != "sample_digest"}
    )
    return sample


def generate_to_directory(
    out_dir: str | Path,
    *,
    seed: int = 42,
    scenario: str = "critical",
) -> dict[str, Any]:
    sample = generate_sample(seed=seed, scenario=scenario)
    target = Path(out_dir)
    write_json(target / "sample.json", sample)
    write_json(
        target / "generation_summary.json",
        {
            "sample_id": sample["sample_id"],
            "seed": seed,
            "scenario": scenario,
            "vertices": len(sample["mesh"]["vertices"]),
            "triangles": len(sample["mesh"]["triangles"]),
            "path_points": len(sample["path"]["points"]),
            "path_segments": len(sample["path"]["connections"]),
            "layers": [layer["layer_id"] for layer in sample["stroke"]["layers"]],
            "sample_digest": sample["sample_digest"],
        },
    )
    return sample
