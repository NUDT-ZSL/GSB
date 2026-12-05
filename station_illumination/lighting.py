from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .physics import analytic_irradiance, evaluate_point
from .util import EPS, round_float, vec3


@dataclass
class SurfaceComputation:
    name: str
    mesh: dict[str, Any]
    faces: list[dict[str, Any]]
    direct_grid: np.ndarray
    unoccluded_grid: np.ndarray
    visibility_grid: np.ndarray
    per_light_visibility_grid: dict[str, np.ndarray]
    sample_count: int
    scale_factors: dict[str, float]

    @property
    def count_x(self) -> int:
        return int(self.mesh["count_x"])

    @property
    def count_y(self) -> int:
        return int(self.mesh["count_y"])

    @property
    def x_min(self) -> float:
        return float(self.mesh["origin"][0])

    @property
    def y_min(self) -> float:
        return float(self.mesh["origin"][1])

    @property
    def cell_x(self) -> float:
        return float(self.mesh["cell_size_m"][0])

    @property
    def cell_y(self) -> float:
        return float(self.mesh["cell_size_m"][1])

    def sample_grid(self, grid: np.ndarray, point: np.ndarray) -> float:
        return bilinear_sample(
            grid,
            point,
            self.x_min,
            self.y_min,
            self.cell_x,
            self.cell_y,
        )

    def point_data(self, point: np.ndarray) -> dict[str, float]:
        return {
            "direct_lux": self.sample_grid(self.direct_grid, point),
            "unoccluded_lux": self.sample_grid(self.unoccluded_grid, point),
            "visibility_weight": self.sample_grid(self.visibility_grid, point),
        }

    def fully_occluded_faces(self) -> list[str]:
        return [
            str(face["id"])
            for face in self.faces
            if face["visibility_state"] == "fully_occluded"
        ]

    def to_json(self) -> dict[str, Any]:
        return {
            "surface": self.name,
            "mesh": {
                "origin": self.mesh["origin"],
                "length_x_m": self.mesh["length_x_m"],
                "width_y_m": self.mesh["width_y_m"],
                "cell_size_m": self.mesh["cell_size_m"],
                "count_x": self.mesh["count_x"],
                "count_y": self.mesh["count_y"],
                "normal": self.mesh["normal"],
            },
            "sample_count_per_light": self.sample_count,
            "light_scale_factors": self.scale_factors,
            "faces": self.faces,
            "fully_occluded_face_ids": self.fully_occluded_faces(),
            "summary": surface_summary(self.faces),
        }


def bilinear_sample(
    grid: np.ndarray,
    point: np.ndarray,
    x_min: float,
    y_min: float,
    cell_x: float,
    cell_y: float,
) -> float:
    array = np.asarray(grid, dtype=np.float64)
    count_y, count_x = array.shape
    local_x = (float(point[0]) - x_min) / cell_x - 0.5
    local_y = (float(point[1]) - y_min) / cell_y - 0.5
    if local_x < 0.0 or local_y < 0.0 or local_x > count_x - 1 or local_y > count_y - 1:
        x_index = int(np.clip(np.floor(local_x + 0.5), 0, count_x - 1))
        y_index = int(np.clip(np.floor(local_y + 0.5), 0, count_y - 1))
        return float(array[y_index, x_index])
    x0 = int(np.clip(np.floor(local_x), 0, count_x - 1))
    y0 = int(np.clip(np.floor(local_y), 0, count_y - 1))
    x1 = min(x0 + 1, count_x - 1)
    y1 = min(y0 + 1, count_y - 1)
    wx = float(local_x - x0)
    wy = float(local_y - y0)
    value = (
        array[y0, x0] * (1.0 - wx) * (1.0 - wy)
        + array[y0, x1] * wx * (1.0 - wy)
        + array[y1, x0] * (1.0 - wx) * wy
        + array[y1, x1] * wx * wy
    )
    return float(value)


def classify_visibility(
    unoccluded_lux: float,
    visible_lux: float,
    visibility_weight: float,
    config: dict[str, Any],
) -> str:
    zero_eps = float(config["visibility"]["zero_weight_epsilon"])
    full_eps = float(config["visibility"]["full_weight_epsilon"])
    if unoccluded_lux <= zero_eps:
        return "unlit"
    if visible_lux <= zero_eps or visibility_weight <= zero_eps:
        return "fully_occluded"
    if visibility_weight >= 1.0 - full_eps:
        return "fully_visible"
    return "partially_occluded"


def _face_error_estimate(
    project: dict[str, Any],
    face: dict[str, Any],
    sample_count: int,
    full: dict[str, Any],
    scale_factors: dict[str, float],
) -> dict[str, Any]:
    config = project["analysis_config"]
    half_count = max(
        int(config["sampling"]["minimum_samples"]),
        int(round(sample_count * float(config["sampling"]["discretization_half_sample_ratio"]))),
    )
    half = evaluate_point(
        project,
        vec3(face["center"]),
        vec3(face["normal"]),
        sample_count=half_count,
        light_scale_factors=scale_factors,
    )
    analytic = sum(
        analytic_irradiance(
            light,
            vec3(face["center"]),
            vec3(face["normal"]),
            float(scale_factors.get(str(light["id"]), 1.0)),
        )
        for light in project["lights"]
    )
    receiver_cosines = []
    source_cosines = []
    for light in project["lights"]:
        vector = vec3(light["center"]) - vec3(face["center"])
        distance = float(np.linalg.norm(vector))
        receiver_cosines.append(
            max(0.0, float(np.dot(vec3(face["normal"]), vector / max(distance, EPS))))
        )
        source_cosines.append(
            abs(float(np.dot(vec3(light["normal"]), vector / max(distance, EPS))))
        )
    partial = bool(0.01 < full["visibility_weight"] < 0.99)
    unoccluded_error = abs(float(full["unoccluded_lux"] - analytic))
    relative_error = unoccluded_error / max(float(analytic), EPS)
    visibility_delta = abs(float(full["visibility_weight"] - half["visibility_weight"]))
    direct_delta = abs(float(full["direct_lux"] - half["direct_lux"]))
    return {
        "grazing_incidence": bool(
            min(receiver_cosines) < 0.25 or min(source_cosines) < 0.25
        ),
        "partially_occluded": partial,
        "flagged": bool(
            partial or min(receiver_cosines) < 0.25 or min(source_cosines) < 0.25
        ),
        "analytic_unoccluded_lux": round_float(analytic),
        "unoccluded_sampling_error_lux": round_float(unoccluded_error),
        "unoccluded_sampling_error_relative": round_float(relative_error),
        "direct_half_sample_delta_lux": round_float(direct_delta),
        "visibility_half_sample_delta": round_float(visibility_delta),
        "receiver_cosine_min": round_float(min(receiver_cosines)),
        "source_cosine_min": round_float(min(source_cosines)),
    }


def compute_surface(
    project: dict[str, Any],
    surface_name: str,
    sample_count: int | None = None,
    light_scale_factors: dict[str, float] | None = None,
    include_error_estimates: bool = True,
) -> SurfaceComputation:
    mesh = project["station"][surface_name]
    config = project["analysis_config"]
    count = int(sample_count or config["sampling"]["samples_per_light"])
    scales = {
        str(light["id"]): float((light_scale_factors or {}).get(str(light["id"]), 1.0))
        for light in project["lights"]
    }
    faces: list[dict[str, Any]] = []
    direct_values: list[float] = []
    unoccluded_values: list[float] = []
    visibility_values: list[float] = []
    per_light_values: dict[str, list[float]] = {
        str(light["id"]): [] for light in project["lights"]
    }
    for mesh_face in mesh["faces"]:
        point = vec3(mesh_face["center"])
        normal = vec3(mesh_face["normal"])
        result = evaluate_point(
            project,
            point,
            normal,
            sample_count=count,
            light_scale_factors=scales,
        )
        state = classify_visibility(
            float(result["unoccluded_lux"]),
            float(result["direct_lux"]),
            float(result["visibility_weight"]),
            config,
        )
        face_output = {
            "id": str(mesh_face["id"]),
            "i": int(mesh_face["i"]),
            "j": int(mesh_face["j"]),
            "center": mesh_face["center"],
            "normal": mesh_face["normal"],
            "area_m2": mesh_face["area_m2"],
            "direct_lux": round_float(result["direct_lux"]),
            "unoccluded_lux": round_float(result["unoccluded_lux"]),
            "visibility_weight": round_float(result["visibility_weight"]),
            "visibility_state": state,
            "blocked_sample_count": int(result["blocked_sample_count"]),
            "sample_count": int(result["sample_count"]),
            "per_light": [
                {
                    "light_id": item["light_id"],
                    "visible_lux": round_float(item["visible_lux"]),
                    "unoccluded_lux": round_float(item["unoccluded_lux"]),
                    "visibility_weight": round_float(item["visibility_weight"]),
                    "visibility_state": (
                        "unlit"
                        if float(item["unoccluded_lux"]) <= float(config["visibility"]["zero_weight_epsilon"])
                        else "fully_visible"
                        if int(item["blocked_sample_count"]) == 0
                        else "fully_occluded"
                        if float(item["visible_lux"]) <= float(config["visibility"]["zero_weight_epsilon"])
                        else "partially_occluded"
                    ),
                    "blocked_sample_count": int(item["blocked_sample_count"]),
                    "occluder_ids": item["occluder_ids"],
                }
                for item in result["per_light"]
            ],
            "occluder_ids": result["occluder_ids"],
        }
        if include_error_estimates:
            face_output["discretization_error"] = _face_error_estimate(
                project,
                face_output,
                count,
                result,
                scales,
            )
        faces.append(face_output)
        direct_values.append(float(result["direct_lux"]))
        unoccluded_values.append(float(result["unoccluded_lux"]))
        visibility_values.append(float(result["visibility_weight"]))
        for item in result["per_light"]:
            per_light_values[str(item["light_id"])].append(float(item["visibility_weight"]))
    shape = (int(mesh["count_y"]), int(mesh["count_x"]))
    direct_grid = np.asarray(direct_values, dtype=np.float64).reshape(shape)
    unoccluded_grid = np.asarray(unoccluded_values, dtype=np.float64).reshape(shape)
    visibility_grid = np.asarray(visibility_values, dtype=np.float64).reshape(shape)
    per_light_visibility_grid = {
        light_id: np.asarray(values, dtype=np.float64).reshape(shape)
        for light_id, values in per_light_values.items()
    }
    return SurfaceComputation(
        name=surface_name,
        mesh=mesh,
        faces=faces,
        direct_grid=direct_grid,
        unoccluded_grid=unoccluded_grid,
        visibility_grid=visibility_grid,
        per_light_visibility_grid=per_light_visibility_grid,
        sample_count=count,
        scale_factors=scales,
    )


def surface_summary(faces: list[dict[str, Any]]) -> dict[str, Any]:
    if not faces:
        return {
            "face_count": 0,
            "direct_lux": {"min": 0.0, "mean": 0.0, "max": 0.0},
            "visibility_weight": {"min": 0.0, "mean": 0.0, "max": 0.0},
            "fully_visible_count": 0,
            "partially_occluded_count": 0,
            "fully_occluded_count": 0,
            "flagged_error_face_count": 0,
        }
    direct = np.asarray([face["direct_lux"] for face in faces], dtype=np.float64)
    visible = np.asarray([face["visibility_weight"] for face in faces], dtype=np.float64)
    states = [face["visibility_state"] for face in faces]
    flagged = sum(
        1
        for face in faces
        if bool(face.get("discretization_error", {}).get("flagged", False))
    )
    per_light_counts: dict[str, dict[str, int]] = {}
    for face in faces:
        for item in face["per_light"]:
            light_counts = per_light_counts.setdefault(
                str(item["light_id"]),
                {
                    "fully_visible": 0,
                    "partially_occluded": 0,
                    "fully_occluded": 0,
                    "unlit": 0,
                },
            )
            light_counts[str(item["visibility_state"])] += 1
    return {
        "face_count": len(faces),
        "direct_lux": {
            "min": round_float(np.min(direct)),
            "mean": round_float(np.mean(direct)),
            "max": round_float(np.max(direct)),
        },
        "visibility_weight": {
            "min": round_float(np.min(visible)),
            "mean": round_float(np.mean(visible)),
            "max": round_float(np.max(visible)),
        },
        "fully_visible_count": states.count("fully_visible"),
        "partially_occluded_count": states.count("partially_occluded"),
        "fully_occluded_count": states.count("fully_occluded"),
        "flagged_error_face_count": flagged,
        "per_light_visibility_state_counts": per_light_counts,
    }
