"""End-to-end diagnosis, persistent snapshots, and incremental live checks."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_VERSION
from .attribution import attribute_regions
from .diagnostics import render_diagnostics
from .errors import E_INVALID_ARGUMENT, E_LIGHT_NOT_FOUND, BusinessError
from .geometry import percentile_summary
from .generation import Scene
from .lights import LightSet
from .optics import PixelOptics, prepare_pixel_optics
from .sampling import SamplingResult, changed_light_sample_difference, run_sampling
from .storage import load_snapshot, save_snapshot, snapshot_lights, write_json


def _lights_hash(lights: LightSet) -> str:
    return hashlib.sha256(lights.hash_bytes()).hexdigest()


def prepare_view_optics(scene: Scene, view_index: int, lights: LightSet | None = None) -> PixelOptics:
    lights = scene.lights if lights is None else lights
    return prepare_pixel_optics(
        scene.arrays["pixel_points"][view_index],
        scene.arrays["pixel_normals"][view_index],
        scene.arrays["pixel_valid"][view_index],
        scene.arrays["camera_rays"][view_index],
        scene.arrays["normal_diff_magnitude"][view_index],
        lights,
        scene.direction_config,
    )


def _convergence(estimate: np.ndarray, reference: np.ndarray, valid: np.ndarray, tolerance: float) -> tuple[np.ndarray, np.ndarray]:
    error = np.abs(estimate - reference)
    converged = valid & np.isfinite(error) & (error <= tolerance)
    return error, converged


def _unconverged_records(
    error: np.ndarray,
    converged: np.ndarray,
    valid: np.ndarray,
    standard_error: np.ndarray,
    sample_count: np.ndarray,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    ys, xs = np.where(valid & ~converged)
    for y, x in zip(ys.tolist(), xs.tolist()):
        records.append(
            {
                "x": int(x),
                "y": int(y),
                "absolute_error": float(error[y, x]),
                "final_standard_error": float(standard_error[y, x]),
                "sample_count": int(sample_count[y, x]),
            }
        )
    records.sort(key=lambda item: item["absolute_error"], reverse=True)
    return records


def _sampling_summary(result: SamplingResult, valid: np.ndarray, tolerance: float) -> dict[str, Any]:
    high = result.high_variance_mask & valid
    insufficient = result.insufficient_mask & valid
    resampled = result.resampled_mask & valid
    return {
        "valid_pixels": int(valid.sum()),
        "high_variance_pixels": int(high.sum()),
        "sampling_insufficient_pixels": int(insufficient.sum()),
        "resampled_pixels": int(resampled.sum()),
        "initial_sample_count_values": sorted(int(value) for value in np.unique(result.initial_sample_count[valid])),
        "final_sample_count_values": sorted(int(value) for value in np.unique(result.sample_count[valid])),
        "initial_variance_max": float(np.max(result.initial_variance[valid])) if np.any(valid) else 0.0,
        "final_standard_error_max": float(np.max(result.standard_error[valid])) if np.any(valid) else 0.0,
        "tolerance": float(tolerance),
        "importance_weight_summary": result.resample_weight_summary or {},
    }


def _pixel_records(
    estimate: np.ndarray,
    initial_estimate: np.ndarray,
    reference: np.ndarray,
    error: np.ndarray,
    converged: np.ndarray,
    variance: np.ndarray,
    standard_error: np.ndarray,
    initial_variance: np.ndarray,
    initial_standard_error: np.ndarray,
    sample_count: np.ndarray,
    initial_sample_count: np.ndarray,
    high_variance: np.ndarray,
    insufficient: np.ndarray,
    resampled: np.ndarray,
    normal_diff: np.ndarray,
    valid: np.ndarray,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for y in range(valid.shape[0]):
        for x in range(valid.shape[1]):
            records.append(
                {
                    "x": x,
                    "y": y,
                    "valid": bool(valid[y, x]),
                    "irradiance": float(estimate[y, x]) if np.isfinite(estimate[y, x]) else None,
                    "initial_irradiance": float(initial_estimate[y, x])
                    if np.isfinite(initial_estimate[y, x])
                    else None,
                    "reference_irradiance": float(reference[y, x]),
                    "error": float(error[y, x]) if np.isfinite(error[y, x]) else None,
                    "converged": bool(converged[y, x]),
                    "variance": float(variance[y, x]) if np.isfinite(variance[y, x]) else None,
                    "standard_error": float(standard_error[y, x])
                    if np.isfinite(standard_error[y, x])
                    else None,
                    "initial_variance": float(initial_variance[y, x])
                    if np.isfinite(initial_variance[y, x])
                    else None,
                    "initial_standard_error": float(initial_standard_error[y, x])
                    if np.isfinite(initial_standard_error[y, x])
                    else None,
                    "sample_count": int(sample_count[y, x]),
                    "initial_sample_count": int(initial_sample_count[y, x]),
                    "high_variance": bool(high_variance[y, x]),
                    "sampling_insufficient": bool(insufficient[y, x]),
                    "resampled": bool(resampled[y, x]),
                    "normal_diff_magnitude": float(normal_diff[y, x]),
                }
            )
    return records


def _snapshot_arrays(
    scene: Scene,
    view_index: int,
    result: SamplingResult,
    error: np.ndarray,
    converged: np.ndarray,
) -> dict[str, np.ndarray]:
    return {
        "irradiance": result.irradiance.astype(np.float64),
        "initial_irradiance": result.initial_irradiance.astype(np.float64),
        "reference_irradiance": scene.arrays["reference_irradiance"][view_index].astype(np.float64),
        "variance": result.variance.astype(np.float64),
        "standard_error": result.standard_error.astype(np.float64),
        "initial_variance": result.initial_variance.astype(np.float64),
        "initial_standard_error": result.initial_standard_error.astype(np.float64),
        "sample_count": result.sample_count.astype(np.int32),
        "initial_sample_count": result.initial_sample_count.astype(np.int32),
        "high_variance_mask": result.high_variance_mask.astype(bool),
        "insufficient_mask": result.insufficient_mask.astype(bool),
        "resampled_mask": result.resampled_mask.astype(bool),
        "effective_sample_size": result.effective_sample_size.astype(np.float64),
        "normal_diff_magnitude": scene.arrays["normal_diff_magnitude"][view_index].astype(np.float64),
        "error": error.astype(np.float64),
        "converged_mask": converged.astype(bool),
        "valid_mask": scene.arrays["pixel_valid"][view_index].astype(bool),
        "aberration_brightness": scene.arrays["aberration_brightness"][view_index].astype(np.float64),
        "known_aberration_mask": scene.arrays["known_aberration_mask"][view_index].astype(bool),
        "known_noise_mask": scene.arrays["known_noise_mask"][view_index].astype(bool),
    }


def _snapshot_metadata(
    scene: Scene,
    view_index: int,
    kind: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    view = scene.view(view_index)
    metadata = {
        "schema_version": SCHEMA_VERSION,
        "kind": kind,
        "scene_seed": scene.seed,
        "geometry_hash": scene.geometry_hash,
        "scene_hash": scene.scene_hash,
        "lights_hash": _lights_hash(scene.lights),
        "lights": scene.lights.as_dict(),
        "view_index": view_index,
        "view_id": view.view_id,
        "resolution": [view.height, view.width],
        "sampling_config": scene.sampling_config,
        "direction_config": scene.direction_config.as_dict(),
        "camera": view.as_dict(),
    }
    if extra:
        metadata.update(extra)
    return metadata


def _build_report(
    scene: Scene,
    view_index: int,
    result: SamplingResult,
    error: np.ndarray,
    converged: np.ndarray,
    attribution: dict[str, Any],
    diagnostics: dict[str, str],
    initial_directions_path: str | None,
    snapshot_info: dict[str, str],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    view = scene.view(view_index)
    valid = scene.arrays["pixel_valid"][view_index]
    tolerance = float(scene.sampling_config["tolerance"])
    unconverged = _unconverged_records(
        error, converged, valid, result.standard_error, result.sample_count
    )
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "scene": {
            "scene_hash": scene.scene_hash,
            "geometry_hash": scene.geometry_hash,
            "seed": scene.seed,
            "mirror_bounds": scene.metadata["mirror_bounds"],
            "mesh_grid_n": scene.metadata["mesh_grid_n"],
        },
        "view": view.as_dict(),
        "lights": scene.lights.as_dict(),
        "light_parameters_hash": _lights_hash(scene.lights),
        "sampling_config": scene.sampling_config,
        "direction_config": scene.direction_config.as_dict(),
        "normal_field": {
            "method": "barycentric interpolation on deterministic split-quad triangle mesh",
            "normal_difference_magnitude": percentile_summary(
                scene.arrays["normal_diff_magnitude"][view_index], valid
            ),
            "per_pixel_units": "sum of pixel-space horizontal and vertical normal-vector difference magnitudes",
        },
        "sampling": _sampling_summary(result, valid, tolerance),
        "convergence": {
            "tolerance": tolerance,
            "reference": "per-pixel analytic reflected irradiance",
            "converged_pixels": int(converged.sum()),
            "valid_pixels": int(valid.sum()),
            "converged_fraction": float(converged.sum() / max(int(valid.sum()), 1)),
            "mean_absolute_error": float(np.mean(error[valid])) if np.any(valid) else 0.0,
            "rms_error": float(np.sqrt(np.mean(error[valid] ** 2))) if np.any(valid) else 0.0,
            "max_absolute_error": float(np.max(error[valid])) if np.any(valid) else 0.0,
            "unconverged_pixel_count": len(unconverged),
            "unconverged_pixels": unconverged,
        },
        "attribution": attribution,
        "diagnostics": diagnostics,
        "snapshot": snapshot_info,
        "initial_directions_artifact": initial_directions_path,
        "unified_pixel_data": {
            "fields": [
                "x",
                "y",
                "valid",
                "irradiance",
                "initial_irradiance",
                "reference_irradiance",
                "error",
                "variance",
                "standard_error",
                "sample_count",
                "sampling_insufficient",
                "high_variance",
                "resampled",
                "normal_diff_magnitude",
            ],
            "pixels": _pixel_records(
                result.irradiance,
                result.initial_irradiance,
                scene.arrays["reference_irradiance"][view_index],
                error,
                converged,
                result.variance,
                result.standard_error,
                result.initial_variance,
                result.initial_standard_error,
                result.sample_count,
                result.initial_sample_count,
                result.high_variance_mask,
                result.insufficient_mask,
                result.resampled_mask,
                scene.arrays["normal_diff_magnitude"][view_index],
                valid,
            ),
        },
    }
    if extra:
        report.update(extra)
    return report


def diagnose_scene(
    scene: Scene,
    view_index: int,
    output_root: str | Path,
    store_initial_directions: bool = True,
) -> dict[str, Any]:
    output_root = Path(output_root)
    optics = prepare_view_optics(scene, view_index)
    result = run_sampling(
        optics,
        scene.lights,
        scene.arrays["sample_budget_map"][view_index],
        scene.seed,
        view_index,
        scene.sampling_config,
        store_initial_directions=store_initial_directions,
    )
    reference = scene.arrays["reference_irradiance"][view_index]
    valid = scene.arrays["pixel_valid"][view_index]
    error, converged = _convergence(
        result.irradiance, reference, valid, float(scene.sampling_config["tolerance"])
    )
    attribution = attribute_regions(
        reference,
        scene.arrays["aberration_brightness"][view_index],
        result.irradiance,
        error,
        result.initial_variance,
        result.standard_error,
        result.sample_count,
        result.insufficient_mask,
        result.high_variance_mask,
        scene.arrays["pixel_points"][view_index],
        valid,
        float(scene.sampling_config["tolerance"]),
        int(scene.sampling_config["min_region_pixels"]),
        float(scene.sampling_config["aberration_signal_threshold"]),
    )
    view = scene.view(view_index)
    diagnostics = render_diagnostics(
        output_root / "diagnostics",
        view.view_id,
        result.irradiance,
        reference,
        result.initial_variance,
        result.standard_error,
        result.sample_count,
        result.high_variance_mask,
        result.insufficient_mask,
        scene.arrays["aberration_brightness"][view_index],
        attribution["regions"],
        valid,
        float(scene.sampling_config["aberration_signal_threshold"]),
    )
    directions_path: str | None = None
    if result.initial_directions is not None:
        artifact_dir = output_root / "artifacts"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        artifact = artifact_dir / f"{view.view_id}_initial_reflection_directions.npz"
        np.savez_compressed(
            artifact,
            initial_reflection_directions=result.initial_directions,
            initial_sample_count=result.initial_sample_count.astype(np.int32),
            valid_mask=valid,
            direction_sigma=optics.sigma.astype(np.float32),
        )
        directions_path = str(artifact)

    snapshot_arrays = _snapshot_arrays(scene, view_index, result, error, converged)
    snapshot_metadata = _snapshot_metadata(
        scene,
        view_index,
        kind="full",
        extra={"initial_directions_artifact": directions_path},
    )
    snapshot_info = save_snapshot(output_root, snapshot_arrays, snapshot_metadata)
    report = _build_report(
        scene,
        view_index,
        result,
        error,
        converged,
        attribution,
        diagnostics,
        directions_path,
        snapshot_info,
    )
    report_path = output_root / "reports" / f"{view.view_id}_report.json"
    write_json(report_path, report)
    report["report_path"] = str(report_path)
    write_json(report_path, report)
    return report


MERGE_KEYS = (
    "irradiance",
    "initial_irradiance",
    "variance",
    "standard_error",
    "initial_variance",
    "initial_standard_error",
    "sample_count",
    "initial_sample_count",
    "high_variance_mask",
    "insufficient_mask",
    "resampled_mask",
    "effective_sample_size",
)


def incremental_light_update(
    scene: Scene,
    view_index: int,
    base_snapshot_path: str | Path,
    output_root: str | Path,
    light_index: int | None = None,
    light_id: str | None = None,
    run_full_check: bool = True,
) -> dict[str, Any]:
    output_root = Path(output_root)
    view = scene.view(view_index)
    old_arrays, old_metadata = load_snapshot(
        base_snapshot_path,
        expected_geometry_hash=scene.geometry_hash,
        expected_view_index=view_index,
        expected_resolution=view.resolution,
    )
    old_lights = snapshot_lights(old_metadata)
    if old_lights.count != scene.lights.count:
        raise BusinessError(
            E_LIGHT_NOT_FOUND,
            "snapshot and current scene have different light counts",
            {"snapshot_lights": old_lights.count, "scene_lights": scene.lights.count},
        )
    if light_id is not None:
        try:
            light_index = scene.lights.index(light_id)
        except KeyError as exc:
            raise BusinessError(E_LIGHT_NOT_FOUND, f"light id not found: {light_id}", {"light_id": light_id}) from exc
    if light_index is None:
        differences = []
        for index in range(scene.lights.count):
            position_change = np.linalg.norm(scene.lights.positions[index] - old_lights.positions[index])
            intensity_change = abs(float(scene.lights.intensity[index] - old_lights.intensity[index]))
            if position_change > 1e-12 or intensity_change > 1e-12:
                differences.append(index)
        if len(differences) != 1:
            raise BusinessError(
                E_INVALID_ARGUMENT,
                "exactly one changed light must be specified or inferable",
                {"changed_light_indices": differences},
            )
        light_index = differences[0]
    if light_index < 0 or light_index >= scene.lights.count:
        raise BusinessError(
            E_LIGHT_NOT_FOUND,
            "light index outside the valid range",
            {"light_index": int(light_index), "light_count": scene.lights.count},
        )

    old_light = old_lights.with_light(light_index)
    optics = prepare_view_optics(scene, view_index)
    affected, max_delta = changed_light_sample_difference(
        optics,
        old_light,
        scene.lights,
        light_index,
        scene.arrays["sample_budget_map"][view_index],
        old_arrays["resampled_mask"].astype(bool),
        scene.lights,
        scene.sampling_config,
        scene.seed,
        view_index,
    )
    affected_pixels = np.flatnonzero(affected.reshape(-1))

    merged = {key: old_arrays[key].copy() for key in MERGE_KEYS}
    new_result = None
    if affected_pixels.size > 0:
        new_result = run_sampling(
            optics,
            scene.lights,
            scene.arrays["sample_budget_map"][view_index],
            scene.seed,
            view_index,
            scene.sampling_config,
            selected_pixels=affected_pixels,
            store_initial_directions=False,
        )
        height, width = view.resolution
        mask2d = affected
        for key in MERGE_KEYS:
            values = getattr(new_result, key)
            merged[key][mask2d] = values[mask2d]

    reference = scene.arrays["reference_irradiance"][view_index]
    valid = scene.arrays["pixel_valid"][view_index]
    error, converged = _convergence(
        merged["irradiance"], reference, valid, float(scene.sampling_config["tolerance"])
    )
    merged_result = SamplingResult(
        irradiance=merged["irradiance"],
        initial_irradiance=merged["initial_irradiance"],
        variance=merged["variance"],
        standard_error=merged["standard_error"],
        initial_variance=merged["initial_variance"],
        initial_standard_error=merged["initial_standard_error"],
        sample_count=merged["sample_count"],
        initial_sample_count=merged["initial_sample_count"],
        high_variance_mask=merged["high_variance_mask"].astype(bool),
        insufficient_mask=merged["insufficient_mask"].astype(bool),
        resampled_mask=merged["resampled_mask"].astype(bool),
        effective_sample_size=merged["effective_sample_size"],
        initial_directions=None,
        resample_weight_summary={"incremental_merge": True},
    )
    attribution = attribute_regions(
        reference,
        scene.arrays["aberration_brightness"][view_index],
        merged_result.irradiance,
        error,
        merged_result.initial_variance,
        merged_result.standard_error,
        merged_result.sample_count,
        merged_result.insufficient_mask,
        merged_result.high_variance_mask,
        scene.arrays["pixel_points"][view_index],
        valid,
        float(scene.sampling_config["tolerance"]),
        int(scene.sampling_config["min_region_pixels"]),
        float(scene.sampling_config["aberration_signal_threshold"]),
    )
    diagnostics = render_diagnostics(
        output_root / "diagnostics",
        f"{view.view_id}_incremental",
        merged_result.irradiance,
        reference,
        merged_result.initial_variance,
        merged_result.standard_error,
        merged_result.sample_count,
        merged_result.high_variance_mask,
        merged_result.insufficient_mask,
        scene.arrays["aberration_brightness"][view_index],
        attribution["regions"],
        valid,
        float(scene.sampling_config["aberration_signal_threshold"]),
    )

    comparison: dict[str, Any] = {
        "full_recompute_performed": bool(run_full_check),
        "pixels_equal": None,
        "pixel_mismatch_count": None,
        "sample_count_mismatch_count": None,
        "first_difference_xy": None,
        "max_absolute_irradiance_difference": None,
    }
    if run_full_check:
        full_result = run_sampling(
            optics,
            scene.lights,
            scene.arrays["sample_budget_map"][view_index],
            scene.seed,
            view_index,
            scene.sampling_config,
            store_initial_directions=False,
        )
        difference = np.abs(merged_result.irradiance - full_result.irradiance)
        difference = np.where(valid, difference, 0.0)
        mismatch = valid & (difference > 0.0)
        count_mismatch = valid & (merged_result.sample_count != full_result.sample_count)
        ys, xs = np.where(mismatch)
        first = [int(xs[0]), int(ys[0])] if xs.size else None
        comparison = {
            "full_recompute_performed": True,
            "pixels_equal": int(np.sum(valid & ~mismatch)),
            "pixel_mismatch_count": int(mismatch.sum()),
            "sample_count_mismatch_count": int(count_mismatch.sum()),
            "first_difference_xy": first,
            "max_absolute_irradiance_difference": float(np.max(difference)),
            "exact_pixel_consistency": bool(mismatch.sum() == 0 and count_mismatch.sum() == 0),
        }

    ys, xs = np.where(affected & valid)
    affected_bbox = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())] if xs.size else None

    snapshot_arrays = _snapshot_arrays(scene, view_index, merged_result, error, converged)
    snapshot_arrays["affected_mask"] = affected.astype(bool)
    snapshot_arrays["changed_light_max_sample_delta"] = max_delta.astype(np.float64)
    snapshot_metadata = _snapshot_metadata(
        scene,
        view_index,
        kind="incremental",
        extra={
            "base_snapshot_id": old_metadata.get("snapshot_id"),
            "changed_light_index": int(light_index),
            "changed_light_id": scene.lights.ids[light_index],
        },
    )
    snapshot_info = save_snapshot(output_root, snapshot_arrays, snapshot_metadata)
    incremental_section = {
        "base_snapshot": {
            "snapshot_id": old_metadata.get("snapshot_id"),
            "scene_hash": old_metadata.get("scene_hash"),
            "lights_hash": old_metadata.get("lights_hash"),
            "path": str(base_snapshot_path),
        },
        "changed_light": {
            "index": int(light_index),
            "id": scene.lights.ids[light_index],
            "old_position": old_lights.positions[light_index].astype(float).tolist(),
            "new_position": scene.lights.positions[light_index].astype(float).tolist(),
            "old_intensity": float(old_lights.intensity[light_index]),
            "new_intensity": float(scene.lights.intensity[light_index]),
        },
        "affected_pixels": {
            "count": int(affected.sum()),
            "fraction_of_valid": float(affected.sum() / max(int(valid.sum()), 1)),
            "bbox_xy": affected_bbox,
            "invalidation_rule": (
                "pixels whose initial reflection samples change hit status/weight for the moved light; "
                "the same deterministic per-pixel sample sequence is used by local and full recomputation"
            ),
            "max_single_sample_weight_change": float(np.max(max_delta)) if max_delta.size else 0.0,
        },
        "local_vs_full": comparison,
    }
    report = _build_report(
        scene,
        view_index,
        merged_result,
        error,
        converged,
        attribution,
        diagnostics,
        old_metadata.get("initial_directions_artifact"),
        snapshot_info,
        extra={"incremental_update": incremental_section},
    )
    report_path = output_root / "reports" / f"{view.view_id}_incremental_report.json"
    report["report_path"] = str(report_path)
    write_json(report_path, report)
    return report
