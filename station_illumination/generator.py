from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from .physics import analytic_irradiance, evaluate_point
from .util import (
    canonical_json_bytes,
    json_safe,
    round_float,
    round_vec,
    stable_unit_float,
    write_json,
)


SCALE_PRESETS: dict[str, dict[str, int]] = {
    "small": {
        "floor_nx": 40,
        "floor_ny": 8,
        "canopy_nx": 20,
        "canopy_ny": 4,
        "viewpoint_count": 4,
        "image_width": 48,
        "image_height": 28,
    },
    "medium": {
        "floor_nx": 64,
        "floor_ny": 12,
        "canopy_nx": 32,
        "canopy_ny": 6,
        "viewpoint_count": 6,
        "image_width": 64,
        "image_height": 32,
    },
    "large": {
        "floor_nx": 96,
        "floor_ny": 16,
        "canopy_nx": 48,
        "canopy_ny": 8,
        "viewpoint_count": 8,
        "image_width": 80,
        "image_height": 40,
    },
}


def analysis_config() -> dict[str, Any]:
    return {
        "schema": "station-illumination-analysis-config/v1",
        "sampling": {
            "sequence": "hammersley-base2",
            "samples_per_light": 512,
            "discretization_half_sample_ratio": 0.5,
            "minimum_samples": 8,
        },
        "visibility": {
            "zero_weight_epsilon": 1.0e-9,
            "full_weight_epsilon": 1.0e-9,
            "partial_weight_definition": "visible_projected_irradiance_fraction",
        },
        "penumbra": {
            "scale_factors": [1.0, 1.45, 1.9],
            "partial_visibility_min": 0.02,
            "partial_visibility_max": 0.95,
            "width_definition": (
                "for the nearest stationary light of each column, max contiguous x-span "
                "of floor cells whose per-light visibility weight is in "
                "[partial_visibility_min, partial_visibility_max], measured on the row "
                "closest to the column center and within the column search half-width"
            ),
            "column_search_half_width_m": 2.4,
            "row_tolerance_m": 0.18,
            "aggregate": "max_over_columns_then_max_over_scales",
            "expected_direction": "reported_without_assumed_monotonicity",
        },
        "heatmap": {
            "projection": "pinhole_floor_intersection_onto_image_plane",
            "boarding_threshold_lux": 50.0,
            "eye_height_m": 1.62,
            "eye_y_m": -1.9,
            "look_y_m": 1.05,
            "look_z_m": 0.0,
            "horizontal_fov_deg": 78.0,
            "occluded_column_pixels": "invalid_not_floor_shading_point",
        },
        "attribution": {
            "fixture_coverage_rule": "mean_unoccluded_lux < boarding_threshold_lux",
            "column_occlusion_rule": "fully_occluded_fraction >= 0.08 or mean_visibility < 0.30",
            "soft_shadow_rule": (
                "mean_unoccluded_lux >= boarding_threshold_lux and "
                "mean_visibility < 0.90 and not column_occlusion"
            ),
            "priority": ["column_occlusion", "fixture_coverage", "soft_shadow"],
        },
        "cache": {
            "cell_size_m": [0.50, 0.26, 0.50],
            "probe_modulus": 4,
            "probe_excluded_residue": 0,
            "dependency_min_light_lux": 0.02,
            "light_dependency_radius_m": 2.5,
            "dependency_movement_margin_m": 0.5,
            "entry_sample_count": 256,
            "fallback_neighbor_count": 4,
            "fallback_radius_m": 2.5,
            "query_frame_height_epsilon_m": 1.0e-6,
            "error_histogram_bins_lux": [0.0, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0],
            "indirect_model": {
                "name": "one-bounce_local_diffuse_probe",
                "floor_albedo": 0.34,
                "canopy_view_factor_fraction": 0.28,
            },
        },
        "consistency": {
            "reference_absolute_tolerance_lux": 1.5,
            "reference_relative_tolerance": 0.03,
            "reference_visibility_tolerance": 0.025,
            "update_changed_epsilon_lux": 1.0e-9,
            "viewpoint_diff_epsilon_lux": 1.0e-10,
            "cell_boundary_tolerance_m": 0.03,
        },
        "default_adjustment": {
            "light_id": "L0",
            "delta_z_m": -0.10,
            "delta_y_m": 0.06,
            "delta_x_m": 0.0,
        },
        "boarding_zone": {
            "x_min_m": 0.5,
            "x_max_m": 15.5,
            "y_min_m": 0.55,
            "y_max_m": 1.65,
        },
    }


def _grid_mesh(
    prefix: str,
    origin: tuple[float, float, float],
    length_x: float,
    width_y: float,
    count_x: int,
    count_y: int,
    normal: tuple[float, float, float],
) -> dict[str, Any]:
    cell_x = length_x / float(count_x)
    cell_y = width_y / float(count_y)
    faces: list[dict[str, Any]] = []
    for index_y in range(count_y):
        for index_x in range(count_x):
            x_min = origin[0] + index_x * cell_x
            y_min = origin[1] + index_y * cell_y
            x_max = x_min + cell_x
            y_max = y_min + cell_y
            center = [x_min + cell_x * 0.5, y_min + cell_y * 0.5, origin[2]]
            faces.append(
                {
                    "id": f"{prefix}{len(faces):05d}",
                    "i": index_x,
                    "j": index_y,
                    "center": round_vec(center),
                    "normal": round_vec(normal),
                    "area_m2": round_float(cell_x * cell_y),
                    "bounds_min": round_vec([x_min, y_min, origin[2]]),
                    "bounds_max": round_vec([x_max, y_max, origin[2]]),
                }
            )
    return {
        "origin": round_vec(origin),
        "length_x_m": round_float(length_x),
        "width_y_m": round_float(width_y),
        "cell_size_m": [round_float(cell_x), round_float(cell_y)],
        "count_x": count_x,
        "count_y": count_y,
        "normal": round_vec(normal),
        "faces": faces,
    }


def _viewpoints(
    seed: int,
    count: int,
    image_width: int,
    image_height: int,
    length_x: float,
    threshold_lux: float,
) -> list[dict[str, Any]]:
    positions = np.linspace(2.0, length_x - 2.0, count)
    rng = np.random.default_rng(seed + 104729)
    viewpoints: list[dict[str, Any]] = []
    for index, base_x in enumerate(positions):
        jitter = float(rng.uniform(-0.08, 0.08))
        x_value = float(base_x + jitter)
        eye = [x_value, -1.9, 1.62]
        look_at = [x_value, 1.05, 0.0]
        viewpoints.append(
            {
                "id": f"V{index:02d}",
                "rider_id": f"B{index + 1:03d}",
                "eye": round_vec(eye),
                "look_at": round_vec(look_at),
                "up": [0.0, 0.0, 1.0],
                "image_width": int(image_width),
                "image_height": int(image_height),
                "horizontal_fov_deg": 78.0,
                "boarding_threshold_lux": round_float(threshold_lux),
                "x_window_m": [
                    round_float(x_value - 2.5),
                    round_float(x_value + 2.5),
                ],
            }
        )
    return viewpoints


def _make_lights(seed: int, length_x: float, canopy_z: float) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed + 65537)
    base_x = np.asarray([0.18, 0.50, 0.82]) * length_x
    cct_choices = [3500, 4000, 4500, 5000]
    lights: list[dict[str, Any]] = []
    for index, x_value in enumerate(base_x):
        center_x = float(x_value + rng.uniform(-0.22, 0.22))
        center_y = float(1.06 + rng.uniform(-0.05, 0.05))
        center_z = float(canopy_z - 0.17 + rng.uniform(-0.02, 0.02))
        size_u = float(3.05 + rng.uniform(-0.08, 0.08))
        size_v = float(0.82 + rng.uniform(-0.04, 0.04))
        radiance = float(360.0 + rng.uniform(-16.0, 16.0))
        cct = int(cct_choices[int(np.floor(stable_unit_float(seed, index, "cct") * len(cct_choices)))])
        luminous_intensity = radiance * size_u * size_v
        lights.append(
            {
                "id": f"L{index}",
                "center": round_vec([center_x, center_y, center_z]),
                "dependency_anchor": round_vec([center_x, center_y, center_z]),
                "normal": [0.0, 0.0, -1.0],
                "axis_u": [1.0, 0.0, 0.0],
                "axis_v": [0.0, 1.0, 0.0],
                "size_u_m": round_float(size_u),
                "size_v_m": round_float(size_v),
                "area_m2": round_float(size_u * size_v),
                "radiance_cd_m2": round_float(radiance),
                "luminous_intensity_cd": round_float(luminous_intensity),
                "color_temperature_k": cct,
                "emission_profile": "lambertian_diffuse",
            }
        )
    return lights


def _make_columns(
    seed: int,
    length_x: float,
    canopy_z: float,
    floor_mesh: dict[str, Any],
) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed + 131071)
    base_x = np.asarray([0.35, 0.65, 0.925]) * length_x
    origin_x = float(floor_mesh["origin"][0])
    origin_y = float(floor_mesh["origin"][1])
    cell_x, cell_y = (float(value) for value in floor_mesh["cell_size_m"])
    count_x = int(floor_mesh["count_x"])
    count_y = int(floor_mesh["count_y"])
    columns: list[dict[str, Any]] = []
    for index, x_value in enumerate(base_x):
        target_x = float(x_value + rng.uniform(-0.06, 0.06))
        target_y = float(1.08 + rng.uniform(-0.05, 0.05))
        index_x = int(np.clip(np.floor((target_x - origin_x) / cell_x), 0, count_x - 1))
        index_y = int(np.clip(np.floor((target_y - origin_y) / cell_y), 0, count_y - 1))
        center_x = origin_x + (index_x + 0.5) * cell_x
        center_y = origin_y + (index_y + 0.5) * cell_y
        half_x = float(0.095 + rng.uniform(-0.008, 0.008))
        half_y = float(0.085 + rng.uniform(-0.008, 0.008))
        height = float(canopy_z - 0.22 + rng.uniform(-0.04, 0.02))
        columns.append(
            {
                "id": f"C{index}",
                "shape": "axis_aligned_rectangular_prism",
                "center": round_vec([center_x, center_y, height * 0.5]),
                "minimum": round_vec([center_x - half_x, center_y - half_y, 0.0]),
                "maximum": round_vec([center_x + half_x, center_y + half_y, height]),
                "half_extents": round_vec([half_x, half_y, height * 0.5]),
                "height_m": round_float(height),
            }
        )
    return columns


def _find_unoccluded_point(
    project: dict[str, Any],
    light: dict[str, Any],
    normal: np.ndarray,
) -> np.ndarray:
    center = np.asarray(light["center"], dtype=np.float64)
    offsets = np.asarray(
        [
            [0.0, 0.0],
            [0.36, 0.0],
            [-0.36, 0.0],
            [0.0, 0.30],
            [0.0, -0.30],
            [0.62, 0.22],
            [-0.62, 0.22],
        ],
        dtype=np.float64,
    )
    for offset in offsets:
        point = np.asarray([center[0] + offset[0], center[1] + offset[1], 0.0], dtype=np.float64)
        check = evaluate_point(project, point, normal, sample_count=96)
        if int(check["blocked_sample_count"]) == 0 and float(check["visibility_weight"]) >= 0.999999:
            return point
    return np.asarray([center[0], center[1], 0.0], dtype=np.float64)


def _find_partial_point(project: dict[str, Any], column: dict[str, Any], normal: np.ndarray) -> np.ndarray:
    center = np.asarray(column["center"], dtype=np.float64)
    half_x = float(column["half_extents"][0])
    half_y = float(column["half_extents"][1])
    offsets = [
        [half_x + 0.035, 0.0],
        [half_x + 0.080, 0.0],
        [half_x + 0.140, 0.0],
        [0.0, half_y + 0.045],
        [0.0, half_y + 0.110],
        [-(half_x + 0.06), 0.0],
    ]
    for offset_x, offset_y in offsets:
        point = np.asarray([center[0] + offset_x, center[1] + offset_y, 0.0], dtype=np.float64)
        check = evaluate_point(project, point, normal, sample_count=128)
        if 0.12 < float(check["visibility_weight"]) < 0.88:
            return point
    return np.asarray([center[0] + half_x + 0.08, center[1], 0.0], dtype=np.float64)


def _reference_samples(project: dict[str, Any]) -> dict[str, Any]:
    normal = np.asarray([0.0, 0.0, 1.0], dtype=np.float64)
    high_count = 16384
    samples: list[dict[str, Any]] = []
    first_light = project["lights"][0]
    second_light = project["lights"][1]
    third_light = project["lights"][2]
    for index, light in enumerate((first_light, second_light, third_light)):
        point = _find_unoccluded_point(project, light, normal)
        unoccluded = sum(analytic_irradiance(item, point, normal) for item in project["lights"])
        high = evaluate_point(project, point, normal, sample_count=high_count)
        expected_visibility = float(high["visibility_weight"])
        expected_direct = unoccluded * expected_visibility
        samples.append(
            {
                "id": f"R{len(samples):03d}",
                "kind": "closed_form_unoccluded_with_reference_visibility",
                "point": round_vec(point),
                "normal": round_vec(normal),
                "expected_direct_lux": round_float(expected_direct),
                "expected_unoccluded_direct_lux": round_float(unoccluded),
                "expected_visibility_weight": round_float(expected_visibility),
                "expected_occluder_ids": high["occluder_ids"],
                "reference_method": "lambert_polygon_edge_closed_form_x_projected_solid_angle",
                "reference_sample_count_per_light": high_count,
                "per_light_expected_unoccluded_lux": [
                    round_float(analytic_irradiance(item, point, normal))
                    for item in project["lights"]
                ],
                "per_light_expected_visibility_weight": [
                    round_float(item["visibility_weight"]) for item in high["per_light"]
                ],
            }
        )
    column = project["columns"][0]
    full_point = np.asarray(column["center"], dtype=np.float64)
    full_point[2] = 0.0
    full_check = evaluate_point(project, full_point, normal, sample_count=512)
    samples.append(
        {
            "id": f"R{len(samples):03d}",
            "kind": "fully_occluded_umbra",
            "point": round_vec(full_point),
            "normal": round_vec(normal),
            "expected_direct_lux": 0.0,
            "expected_visibility_weight": 0.0,
            "expected_occluder_ids": [str(column["id"])],
            "reference_method": "geometric_shadow_umbra",
            "observed_blocked_sample_count": int(full_check["blocked_sample_count"]),
        }
    )
    partial_point = _find_partial_point(project, column, normal)
    high = evaluate_point(project, partial_point, normal, sample_count=high_count)
    samples.append(
        {
            "id": f"R{len(samples):03d}",
            "kind": "partially_occluded_projected_solid_angle",
            "point": round_vec(partial_point),
            "normal": round_vec(normal),
            "expected_direct_lux": round_float(high["direct_lux"]),
            "expected_visibility_weight": round_float(high["visibility_weight"]),
            "expected_occluder_ids": high["occluder_ids"],
            "reference_method": "hammersley_projected_solid_angle_quadrature",
            "reference_sample_count_per_light": high_count,
        }
    )
    second_column = project["columns"][1]
    second_full = np.asarray(second_column["center"], dtype=np.float64)
    second_full[2] = 0.0
    second_check = evaluate_point(project, second_full, normal, sample_count=512)
    samples.append(
        {
            "id": f"R{len(samples):03d}",
            "kind": "fully_occluded_umbra",
            "point": round_vec(second_full),
            "normal": round_vec(normal),
            "expected_direct_lux": 0.0,
            "expected_visibility_weight": 0.0,
            "expected_occluder_ids": [str(second_column["id"])],
            "reference_method": "geometric_shadow_umbra",
            "observed_blocked_sample_count": int(second_check["blocked_sample_count"]),
        }
    )
    return {
        "schema": "station-illuminance-reference-samples/v1",
        "seed": int(project["seed"]),
        "scale": str(project["scale"]),
        "high_resolution_sample_count_per_light": high_count,
        "samples": samples,
    }


def generate_project(seed: int, scale: str = "medium") -> dict[str, Any]:
    if scale not in SCALE_PRESETS:
        raise ValueError(f"unsupported scale {scale!r}; choose from {sorted(SCALE_PRESETS)}")
    preset = SCALE_PRESETS[scale]
    length_x = 16.0
    width_y = 2.6
    canopy_z = 3.55
    config = analysis_config()
    floor = _grid_mesh(
        "F",
        (0.0, 0.0, 0.0),
        length_x,
        width_y,
        preset["floor_nx"],
        preset["floor_ny"],
        (0.0, 0.0, 1.0),
    )
    canopy = _grid_mesh(
        "H",
        (0.0, 0.0, canopy_z),
        length_x,
        width_y,
        preset["canopy_nx"],
        preset["canopy_ny"],
        (0.0, 0.0, -1.0),
    )
    project = {
        "schema": "station-illumination-project/v1",
        "seed": int(seed),
        "scale": scale,
        "deterministic_serialization": {
            "format": "canonical-json-sorted-keys",
            "encoding": "utf-8",
            "newline": "\\n",
            "float_digits": 12,
        },
        "generator": {
            "name": "station_illumination",
            "version": 1,
        },
        "station": {
            "length_x_m": length_x,
            "width_y_m": width_y,
            "canopy_height_m": canopy_z,
            "coordinate_system": "x_along_platform_y_across_platform_z_up",
            "floor": floor,
            "canopy": canopy,
        },
        "columns": _make_columns(seed, length_x, canopy_z, floor),
        "lights": _make_lights(seed, length_x, canopy_z),
        "viewpoints": _viewpoints(
            seed,
            preset["viewpoint_count"],
            preset["image_width"],
            preset["image_height"],
            length_x,
            config["heatmap"]["boarding_threshold_lux"],
        ),
        "analysis_config": config,
        "reference_samples_file": "analytic_reference_samples.json",
    }
    return project


def generate_reference_samples(project: dict[str, Any]) -> dict[str, Any]:
    return _reference_samples(project)


def write_project_bundle(
    outdir: Path,
    seed: int,
    scale: str = "medium",
) -> dict[str, Any]:
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    project = generate_project(seed, scale)
    references = generate_reference_samples(project)
    project_bytes = canonical_json_bytes(json_safe(project))
    reference_bytes = canonical_json_bytes(json_safe(references))
    project_path = outdir / "station_project.json"
    reference_path = outdir / "analytic_reference_samples.json"
    project_path.write_bytes(project_bytes)
    reference_path.write_bytes(reference_bytes)
    manifest = {
        "schema": "station-illumination-project-manifest/v1",
        "seed": int(seed),
        "scale": scale,
        "files": {
            project_path.name: {
                "sha256": hashlib.sha256(project_bytes).hexdigest(),
                "bytes": len(project_bytes),
            },
            reference_path.name: {
                "sha256": hashlib.sha256(reference_bytes).hexdigest(),
                "bytes": len(reference_bytes),
            },
        },
    }
    manifest_path = outdir / "project_manifest.json"
    write_json(manifest_path, manifest)
    return {
        "project": project,
        "references": references,
        "project_path": str(project_path),
        "reference_path": str(reference_path),
        "manifest_path": str(manifest_path),
    }
