"""Deterministic synthetic survey projects and analytic ground truth."""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

import numpy as np

from .model import DEFAULT_CONFIG, SCHEMA
from .util import (
    angle_deg,
    polygon_centroid,
    principal_axis,
    unit,
    write_json,
)


def _catmull_rom_controls(controls: np.ndarray, step: float = 0.08) -> np.ndarray:
    controls = np.asarray(controls, dtype=float)
    points: list[np.ndarray] = []
    for index in range(len(controls) - 1):
        p0 = controls[max(index - 1, 0)]
        p1 = controls[index]
        p2 = controls[index + 1]
        p3 = controls[min(index + 2, len(controls) - 1)]
        segment_length = float(np.linalg.norm(p2 - p1))
        count = max(8, int(math.ceil(segment_length / step)))
        for sample_index in range(count):
            t = sample_index / count
            t2 = t * t
            t3 = t2 * t
            point = 0.5 * (
                2.0 * p1
                + (-p0 + p2) * t
                + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
            )
            points.append(point)
    points.append(controls[-1])
    return np.asarray(points, dtype=float)


def _bezier_controls(
    p0: np.ndarray,
    p1: np.ndarray,
    p2: np.ndarray,
    p3: np.ndarray,
    step: float = 0.08,
) -> np.ndarray:
    approximate_length = (
        float(np.linalg.norm(p1 - p0))
        + float(np.linalg.norm(p2 - p1))
        + float(np.linalg.norm(p3 - p2))
    )
    count = max(16, int(math.ceil(approximate_length / step)))
    points = []
    for index in range(count + 1):
        t = index / count
        inv = 1.0 - t
        points.append(
            inv * inv * inv * p0
            + 3.0 * inv * inv * t * p1
            + 3.0 * inv * t * t * p2
            + t * t * t * p3
        )
    return np.asarray(points, dtype=float)


class AnalyticPath:
    """Arc-length parametrized smooth path with stable heading evaluation."""

    def __init__(self, dense_points: np.ndarray, chainage_offset: float = 0.0):
        deltas = np.diff(dense_points, axis=0)
        lengths = np.linalg.norm(deltas, axis=1)
        cumulative = np.concatenate([[0.0], np.cumsum(lengths)])
        keep = np.concatenate([[True], lengths > 1e-12])
        self.points = dense_points[keep]
        self.cumulative = cumulative[keep]
        self.length = float(self.cumulative[-1])
        self.chainage_offset = chainage_offset

    def point_at_local(self, distance: float) -> np.ndarray:
        value = min(max(float(distance), 0.0), self.length)
        return np.array(
            [
                np.interp(value, self.cumulative, self.points[:, 0]),
                np.interp(value, self.cumulative, self.points[:, 1]),
            ],
            dtype=float,
        )

    def tangent_at_local(self, distance: float) -> np.ndarray:
        value = min(max(float(distance), 0.0), self.length)
        delta = max(0.05, min(1.0, self.length / 200.0))
        before = self.point_at_local(value - delta)
        after = self.point_at_local(value + delta)
        return unit(after - before)

    def sample_table(self, step: float = 1.0) -> list[dict[str, float]]:
        distances = np.arange(0.0, self.length, step)
        if len(distances) == 0 or self.length - distances[-1] > 1e-8:
            distances = np.append(distances, self.length)
        table = []
        for local in distances:
            point = self.point_at_local(float(local))
            tangent = self.tangent_at_local(float(local))
            table.append(
                {
                    "local_chainage": float(local),
                    "chainage": self.chainage_offset + float(local),
                    "x": float(point[0]),
                    "y": float(point[1]),
                    "heading_deg": angle_deg(tangent),
                    "cross_angle_deg": (angle_deg(tangent) + 90.0) % 360.0,
                }
            )
        return table


def _quantized_unique(values: list[float], digits: int = 6) -> list[float]:
    return sorted({round(float(value), digits) for value in values})


def _make_centerline_stations(
    path: AnalyticPath,
    section_local_chainages: list[float],
    measurement_step: float,
    extra_local_chainages: list[float] | None = None,
) -> tuple[list[float], dict[str, float]]:
    grid = list(np.arange(0.0, path.length, measurement_step))
    desired = (
        grid
        + list(section_local_chainages)
        + list(extra_local_chainages or [])
        + [0.0, path.length]
    )
    stations = _quantized_unique(desired)
    section_map: dict[str, float] = {}
    for section_local in section_local_chainages:
        nearest = min(stations, key=lambda value: abs(value - section_local))
        section_map[f"{section_local:.9f}"] = nearest
    return stations, section_map


def generate_project(
    seed: int = 20261129,
    profile: str = "standard",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a deterministic project and its analytic truth."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if profile not in {"standard", "degraded", "critical"}:
        raise ValueError("profile must be 'standard', 'degraded' or 'critical'")
    rng = np.random.default_rng(seed)

    main_controls = np.array(
        [
            [0.0, 0.0],
            [10.0, 0.2],
            [20.0, 1.4],
            [30.0, 2.2],
            [40.0, 1.1],
            [50.0, -0.9],
            [60.0, -1.5],
            [70.0, 0.2],
            [80.0, 2.1],
            [90.0, 3.0],
        ],
        dtype=float,
    )
    main_path = AnalyticPath(_catmull_rom_controls(main_controls))
    junction_local = 43.0
    junction_point = main_path.point_at_local(junction_local)
    junction_tangent = main_path.tangent_at_local(junction_local)
    junction_left = np.array([-junction_tangent[1], junction_tangent[0]])

    branch_p0 = junction_point
    branch_p1 = junction_point + junction_tangent * 8.0 + junction_left * 4.8
    branch_p2 = junction_point + junction_tangent * 22.0 + junction_left * 10.5
    branch_p3 = junction_point + junction_tangent * 42.0 + junction_left * 14.0
    branch_path = AnalyticPath(
        _bezier_controls(branch_p0, branch_p1, branch_p2, branch_p3),
        chainage_offset=junction_local,
    )

    if profile == "degraded":
        main_section_local = [4.0, 17.0, 32.0, 48.0, 63.0, 79.0]
        branch_section_local = [7.0, 19.0, 31.0, 40.0]
        confidence_floor = 0.02
        confidence_ceiling = 0.34
        section_counts = [8, 9, 10, 8, 11, 9, 8, 10, 9, 8]
    else:
        main_section_local = [3.0, 12.0, 22.0, 31.5, 39.0, 48.5, 58.0, 67.0, 76.5, 86.0]
        branch_section_local = [6.0, 15.0, 25.0, 35.0, 42.0]
        confidence_floor = 0.12
        confidence_ceiling = 0.99
        section_counts = [22, 31, 18, 27, 36, 21, 29, 24, 33, 19, 26, 30, 20, 28, 23]

    config = copy.deepcopy(DEFAULT_CONFIG)
    config["confidence_threshold"] = 0.55
    config["design_width"] = 8.0
    config["resample_count"] = 32
    config["seed"] = seed
    config["profile"] = profile
    if profile == "critical":
        # Deliberately leaves two radial coverage gaps. The generator is still
        # deterministic; this profile exists to exercise QC reporting rather
        # than to be accepted as a safe design.
        config["stroke_layers"] = [
            {
                "id": "clearance",
                "name": "净空带",
                "inner_ratio": 0.0,
                "outer_ratio": 0.25,
                "color": "#f6c85f",
            },
            {
                "id": "support",
                "name": "支护带",
                "inner_ratio": 0.40,
                "outer_ratio": 0.62,
                "color": "#6cb6ff",
            },
            {
                "id": "boundary",
                "name": "设计边界带",
                "inner_ratio": 0.78,
                "outer_ratio": 1.00,
                "color": "#e76f8a",
            },
        ]

    main_stations, main_section_map = _make_centerline_stations(
        main_path,
        main_section_local,
        2.35 if profile == "standard" else 4.2,
        [junction_local],
    )
    branch_stations, branch_section_map = _make_centerline_stations(
        branch_path, branch_section_local, 2.7 if profile == "standard" else 5.2
    )

    centerline_points: list[dict[str, Any]] = []
    main_ids: list[str] = []
    branch_ids: list[str] = []
    point_truth: dict[str, dict[str, Any]] = {}

    def add_point(
        point_id: str,
        path: AnalyticPath,
        local_chainage: float,
        *,
        forced_confidence: float | None = None,
        forced_noise: float | None = None,
    ) -> dict[str, Any]:
        true_point = path.point_at_local(local_chainage)
        tangent = path.tangent_at_local(local_chainage)
        normal = np.array([-tangent[1], tangent[0]])
        if forced_confidence is None:
            confidence = float(rng.uniform(confidence_floor, confidence_ceiling))
            if profile == "standard":
                confidence = max(confidence, 0.62)
                if rng.random() < 0.10:
                    confidence = float(rng.uniform(0.18, 0.50))
        else:
            confidence = float(forced_confidence)
        if forced_noise is None:
            if confidence < config["confidence_threshold"]:
                noise = float(rng.normal(0.0, 0.45))
            else:
                noise = float(rng.normal(0.0, 0.065))
        else:
            noise = float(forced_noise)
        along_noise = float(rng.normal(0.0, 0.025))
        measured = true_point + normal * noise + tangent * along_noise
        point = {
            "id": point_id,
            "chainage": path.chainage_offset + local_chainage,
            "x": float(measured[0]),
            "y": float(measured[1]),
            "confidence": confidence,
        }
        centerline_points.append(point)
        point_truth[point_id] = {
            "chainage": point["chainage"],
            "x": float(true_point[0]),
            "y": float(true_point[1]),
            "heading_deg": angle_deg(tangent),
            "noise": float(noise),
        }
        return point

    # Main path. The junction station is deliberately low-confidence in the
    # degraded profile, exercising the weighted degradation path.
    for index, local in enumerate(main_stations):
        point_id = f"CL-M-{index:03d}"
        if abs(local - junction_local) < 1e-7:
            point = add_point(
                point_id,
                main_path,
                local,
                forced_confidence=(0.06 if profile == "degraded" else 0.93),
                forced_noise=(0.72 if profile == "degraded" else 0.02),
            )
            junction_point_id = point_id
        else:
            point = add_point(point_id, main_path, local)
        main_ids.append(point["id"])

    # Branch starts at the shared junction node and then contributes unique
    # stations. Chainage values are branch-global (junction chainage + arc
    # length after the fork).
    branch_ids.append(junction_point_id)
    for index, local in enumerate(branch_stations):
        if local <= 1e-8:
            continue
        point_id = f"CL-N-{index:03d}"
        point = add_point(point_id, branch_path, local)
        branch_ids.append(point["id"])

    branches = [
        {
            "id": "main",
            "label": "主运输巷",
            "parent_id": None,
            "junction_ref": None,
            "point_ids": main_ids,
        },
        {
            "id": "north-lobe",
            "label": "北翼采空区联络巷",
            "parent_id": "main",
            "junction_ref": junction_point_id,
            "point_ids": branch_ids,
        },
    ]
    connections = [
        {
            "id": "J-MAIN-NORTH",
            "kind": "fork",
            "parent_branch": "main",
            "child_branch": "north-lobe",
            "node_ref": junction_point_id,
        }
    ]

    sections: list[dict[str, Any]] = []
    truth_sections: dict[str, dict[str, Any]] = {}

    def add_sections(
        branch_id: str,
        path: AnalyticPath,
        local_chainages: list[float],
        section_map: dict[str, float],
        prefix: str,
        count_offset: int,
    ) -> None:
        for index, requested_local in enumerate(local_chainages):
            local = section_map[f"{requested_local:.9f}"]
            true_center = path.point_at_local(local)
            tangent = path.tangent_at_local(local)
            normal = np.array([-tangent[1], tangent[0]])
            count = section_counts[(count_offset + index) % len(section_counts)]
            base_angles = (np.arange(count, dtype=float) + 0.5) / count * 2.0 * math.pi
            jitter = rng.uniform(-0.34, 0.34, size=count) * (2.0 * math.pi / count)
            angles = np.sort((base_angles + jitter) % (2.0 * math.pi))
            radial_noise = rng.normal(0.0, 0.012, size=count)
            width_radius = config["design_width"] / 2.0
            depth_radius = 0.92 + 0.08 * math.sin(requested_local * 0.37)
            offsets = (
                normal[None, :]
                * (width_radius * (1.0 + radial_noise) * np.cos(angles))[:, None]
                + tangent[None, :]
                * (depth_radius * (1.0 + radial_noise) * np.sin(angles))[:, None]
            )
            points = true_center[None, :] + offsets
            centroid = polygon_centroid(points)
            points = points + (true_center - centroid)[None, :]
            if rng.random() < 0.5:
                points = points[::-1].copy()
            start_shift = int(rng.integers(0, count))
            points = np.roll(points, start_shift, axis=0)
            section_id = f"SEC-{prefix}-{index + 1:02d}"
            # Find the exact centerline station that the section references.
            station_global = path.chainage_offset + local
            ref_candidates = [
                point
                for point in centerline_points
                if point["id"] in (main_ids if branch_id == "main" else branch_ids)
            ]
            ref = min(ref_candidates, key=lambda item: abs(item["chainage"] - station_global))
            section = {
                "id": section_id,
                "branch_id": branch_id,
                "centerline_ref": ref["id"],
                "chainage": ref["chainage"],
                "closed": True,
                "points": points.tolist(),
                "declared_angle_deg": (angle_deg(normal) % 180.0),
            }
            sections.append(section)

            pca, _ = principal_axis(points)
            if float(np.dot(pca, normal)) < 0.0:
                pca = -pca
            truth_sections[section_id] = {
                "id": section_id,
                "branch_id": branch_id,
                "chainage": ref["chainage"],
                "center": [float(true_center[0]), float(true_center[1])],
                "heading_deg": angle_deg(tangent),
                "cross_angle_deg": (angle_deg(tangent) + 90.0) % 360.0,
                "pca_angle_deg": angle_deg(pca) % 180.0,
                "point_count": count,
                "closed": True,
            }

    add_sections("main", main_path, main_section_local, main_section_map, "M", 0)
    add_sections(
        "north-lobe",
        branch_path,
        branch_section_local,
        branch_section_map,
        "N",
        len(main_section_local),
    )

    project = {
        "schema": SCHEMA,
        "project_id": f"Y-MINE-{seed}-{profile}",
        "seed": seed,
        "profile": profile,
        "config": config,
        "centerline_points": centerline_points,
        "branches": branches,
        "connections": connections,
        "sections": sections,
    }

    layers_truth = []
    half_width = config["design_width"] / 2.0
    for layer in config["stroke_layers"]:
        layers_truth.append(
            {
                "id": layer["id"],
                "inner_offset": half_width * layer["inner_ratio"],
                "outer_offset": half_width * layer["outer_ratio"],
                "width": half_width * (layer["outer_ratio"] - layer["inner_ratio"]),
            }
        )

    branch_tangent = branch_path.tangent_at_local(0.0)
    fork_angle = (
        (angle_deg(branch_tangent) - angle_deg(junction_tangent) + 180.0) % 360.0
    ) - 180.0
    truth = {
        "schema": "mine-survey-truth/v1",
        "project_id": project["project_id"],
        "seed": seed,
        "profile": profile,
        "config": copy.deepcopy(config),
        "centerline_points": point_truth,
        "branches": {
            "main": {
                "length": main_path.length,
                "chainage_offset": 0.0,
                "samples": main_path.sample_table(1.0),
            },
            "north-lobe": {
                "length": branch_path.length,
                "chainage_offset": junction_local,
                "samples": branch_path.sample_table(1.0),
            },
        },
        "sections": truth_sections,
        "junctions": [
            {
                "id": "J-MAIN-NORTH",
                "node_ref": junction_point_id,
                "center": [float(junction_point[0]), float(junction_point[1])],
                "parent_heading_deg": angle_deg(junction_tangent),
                "child_heading_deg": angle_deg(branch_tangent),
                "fork_angle_deg": fork_angle,
                "fillet_outer_radius": half_width
                * max(layer["outer_ratio"] for layer in config["stroke_layers"]),
            }
        ],
        "strokes": {"design_width": config["design_width"], "layers": layers_truth},
        "tolerances": copy.deepcopy(config["tolerances"]),
    }
    return project, truth


def write_sample(
    directory: str | Path,
    *,
    seed: int = 20261129,
    profile: str = "standard",
) -> tuple[Path, Path]:
    target = Path(directory)
    project, truth = generate_project(seed=seed, profile=profile)
    project_path = target / "project.json"
    truth_path = target / "truth.json"
    write_json(project_path, project)
    write_json(truth_path, truth)
    return project_path, truth_path


def adjusted_copy(
    project: dict[str, Any],
    *,
    section_id: str,
    chainage: float,
) -> dict[str, Any]:
    """Move a section and its referenced centerline station together.

    This is used by the incremental acceptance scenario. It intentionally does
    not move the measured contour: only station spacing changes.
    """
    # Keep full in-memory precision. Serialization still uses the fixed
    # 8-decimal on-disk representation; rounding here would make an adjusted
    # copy differ numerically from the unadjusted input and defeat cache reuse.
    result = copy.deepcopy(project)
    target = None
    for section in result["sections"]:
        if section["id"] == section_id:
            target = section
            break
    if target is None:
        raise KeyError(section_id)
    old_ref = target["centerline_ref"]
    for point in result["centerline_points"]:
        if point["id"] == old_ref:
            point["chainage"] = float(chainage)
            break
    target["chainage"] = float(chainage)
    return result
