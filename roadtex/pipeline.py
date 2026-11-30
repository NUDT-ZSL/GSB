"""End-to-end full and incremental multi-view surface restoration."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .constants import DEFAULT_PARAMETERS, DEFAULT_THRESHOLDS, SCHEMA_VERSION
from .dataset import Dataset, ViewData, camera_signature, load_dataset
from .decomposition import camera_grazing_maps, decompose_multiview
from .errors import RoadTexError, fail
from .geometry import SurfaceLayout, surface_observations
from .imageops import box_filter, connected_components, dilate, grayscale
from .io import (
    atomic_output,
    ensure_finite,
    load_npy,
    load_rgb,
    read_json,
    save_npy,
    save_png,
    write_json,
)
from .metrics import marking_edge_statistics, ssim_map, structural_similarity
from .report import (
    add_failure,
    build_verification_report,
    write_verification_report,
)
from .reprojection import image_atlas_coordinates, reproject_surface
from .restoration import (
    fuse_marking_labels,
    fuse_stain_mask,
    restore_marking_edges,
    synthesize_stain_regions,
)

ProgressCallback = Callable[[str, dict[str, Any]], None]


def _notify(progress: ProgressCallback | None, stage: str, **payload: Any) -> None:
    if progress is not None:
        progress(stage, payload)


def _merge_options(
    defaults: dict[str, Any], overrides: dict[str, Any] | None
) -> dict[str, Any]:
    result = dict(defaults)
    if overrides:
        unknown = set(overrides) - set(defaults)
        if unknown:
            fail(
                "E_SCHEMA",
                f"Unknown parameter keys: {', '.join(sorted(unknown))}",
                field="parameters",
            )
        result.update(overrides)
    return result


def _coverage_and_residuals(
    valid: np.ndarray, residual: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    coverage = np.sum(valid, axis=0).astype(np.int32)
    residual_mean = np.sum(residual, axis=0) / np.maximum(coverage, 1)
    residual_max = np.max(residual, axis=0)
    return coverage, residual_mean, residual_max


def _coords_from_atlas_mask(mask: np.ndarray, limit: int = 8) -> list[list[int]]:
    coordinates = np.argwhere(np.asarray(mask, dtype=bool))[:limit]
    return [[int(x), int(y)] for y, x in coordinates]


def _render_clear_view(
    view: ViewData,
    layout: SurfaceLayout,
    surface: np.ndarray,
    *,
    sharpen_gain: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    clear_surface, valid = reproject_surface(view.camera, layout, surface)
    original = view.image.astype(np.float64) / 255.0
    clear = clear_surface.copy()
    if sharpen_gain > 0.0:
        detail = clear - box_filter(clear, 1)
        sharpened = np.clip(clear + sharpen_gain * detail, 0.0, 1.0)
        clear[valid] = sharpened[valid]
    clear[~valid] = original[~valid]
    return np.clip(clear, 0.0, 1.0), valid


def _atlas_coords_for_image_pixels(
    view: ViewData,
    layout: SurfaceLayout,
    mask: np.ndarray,
    limit: int = 8,
) -> list[list[int]]:
    atlas_x, atlas_y, valid = image_atlas_coordinates(view.camera, layout)
    selected = np.asarray(mask, dtype=bool) & valid
    coords: list[list[int]] = []
    for y, x in np.argwhere(selected)[:limit]:
        ax = int(round(float(atlas_x[y, x])))
        ay = int(round(float(atlas_y[y, x])))
        if 0 <= ax < layout.width and 0 <= ay < layout.height:
            coords.append([ax, ay])
    return coords


def _compute_view_metrics(
    *,
    view: ViewData,
    layout: SurfaceLayout,
    final_surface: np.ndarray,
    diffuse_luma: np.ndarray,
    specular_masks: np.ndarray,
    valid_atlas: np.ndarray,
    observations_luma: np.ndarray,
    marking_names: dict[int, str],
    projected_markings: np.ndarray,
    projected_stains: np.ndarray,
    thresholds: dict[str, float],
    ssim_radius: int,
    view_sharpen_gain: float,
) -> tuple[dict[str, Any], np.ndarray, np.ndarray, list[dict[str, Any]]]:
    files = [
        str(view.image_path),
        str(view.marking_path),
        str(view.stain_path),
        str(view.reference_path),
    ]
    clear, clear_valid = _render_clear_view(
        view,
        layout,
        final_surface,
        sharpen_gain=view_sharpen_gain,
    )
    reference = view.clean_reference.astype(np.float64) / 255.0
    valid = clear_valid.copy()
    if view.ground_valid is not None:
        valid &= view.ground_valid
    if not np.any(valid):
        fail(
            "E_SURFACE_HOLE",
            "View has no surface pixels after reprojection",
            files=files,
        )
    ssim = structural_similarity(clear, reference, valid, radius=ssim_radius)
    local_ssim = ssim_map(clear, reference, radius=ssim_radius)
    atlas_x, atlas_y, atlas_valid = image_atlas_coordinates(view.camera, layout)
    facility_start = int(
        round(
            (layout.road_y_max - layout.world_y_min)
            / (layout.world_y_max - layout.world_y_min)
            * layout.height
        )
    )
    facility_valid = valid & atlas_valid & (atlas_y >= facility_start)
    facility_ssim = (
        structural_similarity(
            clear, reference, facility_valid, radius=ssim_radius
        )
        if np.any(facility_valid)
        else ssim
    )

    edge_stats = marking_edge_statistics(clear, view.marking_mask, valid, marking_names)
    edge_mean = float(edge_stats["mean_edge_deviation_px"])
    edge_max = float(edge_stats["max_edge_deviation_px"])
    if not np.isfinite(edge_mean):
        edge_mean = 0.0
    if not np.isfinite(edge_max):
        edge_max = 0.0

    original = view.image.astype(np.float64) / 255.0
    stain_selected = (view.stain_mask > 0) & valid
    if np.any(stain_selected):
        stain_residual = float(
            np.mean(np.abs(clear[stain_selected] - reference[stain_selected]))
        )
        stain_observed_difference = float(
            np.mean(np.abs(clear[stain_selected] - original[stain_selected]))
        )
    else:
        stain_residual = 0.0
        stain_observed_difference = 0.0

    selected_specular = specular_masks[view.index] & valid_atlas[view.index]
    if np.any(selected_specular):
        before = np.maximum(observations_luma[view.index] - diffuse_luma, 0.0)
        after = np.maximum(grayscale(final_surface) - diffuse_luma, 0.0)
        energy_before = float(np.sum(before[selected_specular]))
        energy_after = float(np.sum(after[selected_specular]))
        reflection_suppression = float(
            np.clip(1.0 - energy_after / max(energy_before, 1e-9), 0.0, 1.0)
        )
    else:
        reflection_suppression = 1.0

    failures: list[dict[str, Any]] = []
    failed_metrics: list[str] = []
    if ssim < thresholds["ssim_min"]:
        failed_metrics.append("ssim")
        low_ssim = valid & (local_ssim < thresholds["ssim_min"])
        if not np.any(low_ssim):
            low_ssim = valid
        coords = _atlas_coords_for_image_pixels(view, layout, low_ssim)
        add_failure(
            failures,
            "ssim_below_threshold",
            [view.view_id],
            coords,
            ssim,
            thresholds["ssim_min"],
            files,
        )
    if facility_ssim < thresholds["facility_ssim_min"]:
        failed_metrics.append("facility_ssim")
        facility_coords = _atlas_coords_for_image_pixels(
            view, layout, facility_valid
        )
        add_failure(
            failures,
            "facility_ssim_below_threshold",
            [view.view_id],
            facility_coords,
            facility_ssim,
            thresholds["facility_ssim_min"],
            files,
        )
    if edge_mean > thresholds["marking_edge_mean_px"]:
        failed_metrics.append("marking_edge_mean")
        add_failure(
            failures,
            "marking_edge_mean",
            [view.view_id],
            _coords_from_atlas_mask(projected_markings > 0),
            edge_mean,
            thresholds["marking_edge_mean_px"],
            files,
        )
    if edge_max > thresholds["marking_edge_max_px"]:
        failed_metrics.append("marking_edge_max")
        add_failure(
            failures,
            "marking_edge_max",
            [view.view_id],
            _coords_from_atlas_mask(projected_markings > 0),
            edge_max,
            thresholds["marking_edge_max_px"],
            files,
        )
    if stain_residual > thresholds["stain_residual_max"]:
        failed_metrics.append("stain_residual")
        add_failure(
            failures,
            "stain_residual",
            [view.view_id],
            _coords_from_atlas_mask(projected_stains > 0),
            stain_residual,
            thresholds["stain_residual_max"],
            files,
        )
    if reflection_suppression < thresholds["reflection_suppression_min"]:
        failed_metrics.append("reflection_suppression")
        add_failure(
            failures,
            "reflection_suppression",
            [view.view_id],
            _coords_from_atlas_mask(selected_specular),
            reflection_suppression,
            thresholds["reflection_suppression_min"],
            files,
        )
    record = {
        "view_id": view.view_id,
        "stain_residual": stain_residual,
        "stain_observed_difference": stain_observed_difference,
        "reflection_suppression_ratio": reflection_suppression,
        "marking_edge_mean_px": edge_mean,
        "marking_edge_max_px": edge_max,
        "marking_edges": edge_stats["objects"],
        "ssim": ssim,
        "facility_ssim": facility_ssim,
        "low_ssim_pixel_count": int(
            np.count_nonzero(valid & (local_ssim < thresholds["ssim_min"]))
        ),
        "failed_metrics": failed_metrics,
        "files": files,
    }
    return record, clear, local_ssim, failures


def _state_paths(output: Path) -> dict[str, Path]:
    return {
        "npz": output / "state" / "surface_state.npz",
        "run": output / "state" / "run_state.json",
    }


def _write_surface_artifacts(
    output: Path,
    layout: SurfaceLayout,
    view_ids: list[str],
    projection_summary: list[dict[str, Any]],
    observations: np.ndarray,
    valid: np.ndarray,
    residual: np.ndarray,
    coverage: np.ndarray,
    residual_mean: np.ndarray,
    residual_max: np.ndarray,
    diffuse_raw: np.ndarray,
    specular_masks: np.ndarray,
    surface_specular_mask: np.ndarray,
    specular_strength: np.ndarray,
    marking_labels: np.ndarray,
    stain_mask: np.ndarray,
    edge_band: np.ndarray,
    edge_restored: np.ndarray,
    final_surface: np.ndarray,
    stain_records: list[dict[str, Any]],
) -> None:
    projection_dir = output / "projection"
    surface_dir = output / "surface"
    for index in range(observations.shape[0]):
        view_id = view_ids[index]
        save_png(
            projection_dir / f"{view_id}_surface_sample.png",
            np.rint(np.clip(observations[index], 0.0, 1.0) * 255.0),
        )
        save_png(
            projection_dir / f"{view_id}_valid_mask.png",
            valid[index].astype(np.uint8) * 255,
        )
        save_npy(
            projection_dir / f"{view_id}_reprojection_residual.npy",
            residual[index].astype(np.float32),
        )
    save_npy(projection_dir / "coverage_count.npy", coverage.astype(np.int16))
    save_png(
        projection_dir / "coverage_count.png",
        np.rint(coverage / max(int(coverage.max()), 1) * 255.0),
    )
    save_npy(
        projection_dir / "reprojection_residual_mean.npy",
        residual_mean.astype(np.float32),
    )
    save_npy(
        projection_dir / "reprojection_residual_max.npy",
        residual_max.astype(np.float32),
    )
    save_png(
        projection_dir / "reprojection_residual_mean.png",
        np.rint(
            np.clip(residual_mean / max(float(residual_max.max()), 1e-6), 0.0, 1.0)
            * 255.0
        ),
    )
    save_png(projection_dir / "marking_labels.png", marking_labels)
    save_png(projection_dir / "stain_mask.png", stain_mask.astype(np.uint8) * 255)
    write_json(
        projection_dir / "projection_summary.json",
        {"views": projection_summary},
    )

    save_png(surface_dir / "diffuse_raw.png", np.rint(diffuse_raw * 255.0))
    save_png(
        surface_dir / "specular_mask.png",
        surface_specular_mask.astype(np.uint8) * 255,
    )
    save_png(
        surface_dir / "specular_strength.png",
        np.rint(np.clip(specular_strength * 4.0, 0.0, 1.0) * 255.0),
    )
    for index in range(specular_masks.shape[0]):
        save_png(
            surface_dir / f"view_{index:03d}_specular_mask.png",
            specular_masks[index].astype(np.uint8) * 255,
        )
    save_png(surface_dir / "marking_edge_band.png", edge_band.astype(np.uint8) * 255)
    save_png(surface_dir / "edge_restored.png", np.rint(edge_restored * 255.0))
    save_png(surface_dir / "restored_surface.png", np.rint(final_surface * 255.0))
    save_npy(surface_dir / "restored_surface.npy", final_surface.astype(np.float32))

    simulator_dir = output / "simulator"
    save_png(simulator_dir / "surface_atlas.png", np.rint(final_surface * 255.0))
    save_npy(simulator_dir / "surface_atlas.npy", final_surface.astype(np.float32))
    road_end = int(
        round(
            (layout.road_y_max - layout.world_y_min)
            / (layout.world_y_max - layout.world_y_min)
            * layout.height
        )
    )
    save_png(
        simulator_dir / "road_surface.png",
        np.rint(final_surface[:road_end] * 255.0),
    )
    save_png(
        simulator_dir / "facility_surface.png",
        np.rint(final_surface[road_end:] * 255.0),
    )
    write_json(
        surface_dir / "stain_completion.json",
        {
            "regions": stain_records,
            "region_count": len(stain_records),
        },
    )


def _save_state(
    output: Path,
    dataset: Dataset,
    observations: np.ndarray,
    valid: np.ndarray,
    residual: np.ndarray,
    diffuse_raw: np.ndarray,
    final_surface: np.ndarray,
    marking_labels: np.ndarray,
    stain_mask: np.ndarray,
    specular_masks: np.ndarray,
    grazing: np.ndarray,
    coverage: np.ndarray,
    residual_mean: np.ndarray,
    residual_max: np.ndarray,
    parameters: dict[str, Any],
    thresholds: dict[str, float],
) -> None:
    npz = _state_paths(output)["npz"]
    npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        npz,
        observations=observations.astype(np.float64),
        valid=valid.astype(np.uint8),
        residual=residual.astype(np.float64),
        diffuse_raw=diffuse_raw.astype(np.float64),
        final_surface=final_surface.astype(np.float64),
        marking_labels=marking_labels.astype(np.uint8),
        stain_mask=stain_mask.astype(np.uint8),
        specular_masks=specular_masks.astype(np.uint8),
        grazing=grazing.astype(np.float64),
        coverage=coverage.astype(np.int16),
        residual_mean=residual_mean.astype(np.float64),
        residual_max=residual_max.astype(np.float64),
    )
    signatures = {
        view.view_id: camera_signature(dataset, view) for view in dataset.views
    }
    write_json(
        _state_paths(output)["run"],
        {
            "schema_version": SCHEMA_VERSION,
            "dataset_id": dataset.manifest.get("dataset_id"),
            "seed": dataset.manifest.get("generator_seed"),
            "view_ids": [view.view_id for view in dataset.views],
            "signatures": signatures,
            "parameters": parameters,
            "thresholds": thresholds,
            "state_file": "state/surface_state.npz",
        },
    )


def run_full_pipeline(
    dataset_path: str | Path,
    output_dir: str | Path,
    *,
    thresholds: dict[str, Any] | None = None,
    parameters: dict[str, Any] | None = None,
    image_overrides: dict[str, Path] | None = None,
    camera_overrides: dict[str, dict[str, Any]] | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    dataset = load_dataset(
        dataset_path,
        image_overrides=image_overrides,
        camera_overrides=camera_overrides,
    )
    merged_thresholds = _merge_options(DEFAULT_THRESHOLDS, thresholds)
    merged_parameters = _merge_options(DEFAULT_PARAMETERS, parameters)
    files = [str(view.image_path) for view in dataset.views]
    layout = dataset.layout
    _notify(progress, "project", view_count=len(dataset.views))

    observations, valid, residual, projection_summary = surface_observations(
        layout,
        [view.camera for view in dataset.views],
        [view.image.astype(np.float64) / 255.0 for view in dataset.views],
    )
    coverage, residual_mean, residual_max = _coverage_and_residuals(valid, residual)
    holes = coverage == 0
    if np.any(holes):
        fail(
            "E_SURFACE_HOLE",
            "Parameterized surface contains pixels without any view coverage",
            files=files,
            details={
                "hole_pixels": int(holes.sum()),
                "sample_surface_xy": _coords_from_atlas_mask(holes),
            },
        )
    ensure_finite("coverage", coverage.astype(np.float64), files)
    ensure_finite("reprojection residual", residual_mean, files)
    _notify(progress, "decompose")

    grazing = camera_grazing_maps(layout, [view.camera for view in dataset.views])
    decomposition = decompose_multiview(
        observations,
        valid,
        grazing,
        outlier_k=float(merged_parameters["diffuse_outlier_k"]),
        outlier_floor=float(merged_parameters["diffuse_outlier_floor"]),
        specular_threshold=float(merged_thresholds["specular_residual_luma"]),
        local_radius=int(merged_parameters["specular_local_radius"]),
        local_floor=float(merged_parameters["specular_local_floor"]),
    )
    diffuse_raw = decomposition["diffuse"]
    specular_masks = decomposition["specular_masks"]
    surface_specular_mask = decomposition["surface_specular_mask"]
    specular_strength = decomposition["specular_strength"]
    ensure_finite("diffuse decomposition", diffuse_raw, files)

    _notify(progress, "restore")
    marking_labels, _, projected_markings = fuse_marking_labels(
        [view.camera for view in dataset.views],
        [view.marking_mask for view in dataset.views],
        layout,
    )
    stain_mask, _, projected_stains = fuse_stain_mask(
        [view.camera for view in dataset.views],
        [view.stain_mask for view in dataset.views],
        layout,
    )
    marking_exclusion = marking_labels > 0
    if np.any(marking_exclusion):
        specular_masks = specular_masks & ~marking_exclusion[None, :, :]
        surface_specular_mask = np.any(specular_masks, axis=0)
        specular_strength = np.where(
            surface_specular_mask,
            specular_strength,
            0.0,
        )
    fused_conflict = stain_mask & (marking_labels > 0)
    fused_conflict_pixels = int(fused_conflict.sum())
    if fused_conflict_pixels:
        stain_mask = stain_mask & ~fused_conflict
    edge_restored, edge_band = restore_marking_edges(
        diffuse_raw,
        marking_labels,
        radius=int(merged_parameters["edge_band_radius"]),
        blend=float(merged_parameters["edge_guided_blend"]),
    )
    final_surface, stain_records = synthesize_stain_regions(
        edge_restored,
        stain_mask,
        marking_labels,
        patch_size=int(merged_parameters["patch_size"]),
        donor_search_radius=int(merged_parameters["donor_search_radius"]),
        donor_stride=int(merged_parameters["donor_stride"]),
        color_weight=float(merged_parameters["patch_color_weight"]),
        label_weight=float(merged_parameters["patch_label_weight"]),
        orientation_weight=float(merged_parameters["patch_orientation_weight"]),
        distance_weight=float(merged_parameters["patch_distance_weight"]),
    )
    sharpen_gain = float(merged_parameters["surface_sharpen_gain"])
    if sharpen_gain > 0.0:
        detail = final_surface - box_filter(final_surface, 1)
        sharpen_region = ~stain_mask & (marking_labels == 0)
        sharpened = np.clip(final_surface + sharpen_gain * detail, 0.0, 1.0)
        final_surface[sharpen_region] = sharpened[sharpen_region]
    if not np.all(np.isfinite(final_surface)):
        fail("E_NUMERIC", "Restored surface contains non-finite values", files=files)
    if np.any(final_surface < -1e-6) or np.any(final_surface > 1.0 + 1e-6):
        fail("E_NUMERIC", "Restored surface leaves the normalized colour range", files=files)
    _notify(progress, "reproject")

    observations_luma = grayscale(observations)
    diffuse_luma = grayscale(diffuse_raw)
    view_records: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    clear_images: dict[str, np.ndarray] = {}
    ssim_images: dict[str, np.ndarray] = {}
    for view in dataset.views:
        record, clear, local_ssim, view_failures = _compute_view_metrics(
            view=view,
            layout=layout,
            final_surface=final_surface,
            diffuse_luma=diffuse_luma,
            specular_masks=specular_masks,
            valid_atlas=valid,
            observations_luma=observations_luma,
            marking_names=dataset.marking_names,
            projected_markings=projected_markings[view.index],
            projected_stains=projected_stains[view.index],
            thresholds=merged_thresholds,
            ssim_radius=int(merged_parameters["ssim_window"]) // 2,
            view_sharpen_gain=float(merged_parameters["view_sharpen_gain"]),
        )
        view_records.append(record)
        failures.extend(view_failures)
        clear_images[view.view_id] = clear
        ssim_images[view.view_id] = local_ssim

    mean_residual_value = float(residual_mean[coverage > 0].mean())
    if mean_residual_value > merged_thresholds["mean_reprojection_residual_px"]:
        add_failure(
            failures,
            "mean_reprojection_residual",
            [view.view_id for view in dataset.views],
            _coords_from_atlas_mask(
                residual_mean > merged_thresholds["mean_reprojection_residual_px"]
            ),
            mean_residual_value,
            merged_thresholds["mean_reprojection_residual_px"],
            files,
        )
    maximum_residual_value = float(residual_max.max())
    if maximum_residual_value > merged_thresholds["max_reprojection_residual_px"]:
        add_failure(
            failures,
            "max_reprojection_residual",
            [view.view_id for view in dataset.views],
            _coords_from_atlas_mask(
                residual_max > merged_thresholds["max_reprojection_residual_px"]
            ),
            maximum_residual_value,
            merged_thresholds["max_reprojection_residual_px"],
            files,
        )
    under_coverage = (coverage > 0) & (
        coverage < merged_thresholds["min_view_coverage"]
    )
    if np.any(under_coverage):
        add_failure(
            failures,
            "view_coverage_below_min",
            [view.view_id for view in dataset.views],
            _coords_from_atlas_mask(under_coverage),
            float(coverage[under_coverage].min()),
            merged_thresholds["min_view_coverage"],
            files,
        )

    report = build_verification_report(
        dataset_id=str(dataset.manifest.get("dataset_id", dataset.root.name)),
        seed=int(dataset.manifest.get("generator_seed", 0)),
        thresholds=merged_thresholds,
        parameters=merged_parameters,
        projection_summary=projection_summary,
        coverage=coverage,
        residual_mean=residual_mean,
        residual_max=residual_max,
        surface_specular_mask=surface_specular_mask,
        view_records=view_records,
        stain_records=stain_records,
        failures=failures,
        run_mode="full",
    )
    report["fused_mask_conflict_pixels"] = fused_conflict_pixels

    output = Path(output_dir)
    with atomic_output(output) as staging:
        _write_surface_artifacts(
            staging,
            layout,
            [view.view_id for view in dataset.views],
            projection_summary,
            observations,
            valid,
            residual,
            coverage,
            residual_mean,
            residual_max,
            diffuse_raw,
            specular_masks,
            surface_specular_mask,
            specular_strength,
            marking_labels,
            stain_mask,
            edge_band,
            edge_restored,
            final_surface,
            stain_records,
        )
        for view in dataset.views:
            save_png(
                staging / "views" / f"{view.view_id}_clear.png",
                np.rint(clear_images[view.view_id] * 255.0),
            )
            save_png(
                staging / "views" / f"{view.view_id}_ssim.png",
                np.rint(np.clip(ssim_images[view.view_id], 0.0, 1.0) * 255.0),
            )
        _save_state(
            staging,
            dataset,
            observations,
            valid,
            residual,
            diffuse_raw,
            final_surface,
            marking_labels,
            stain_mask.astype(np.uint8),
            specular_masks,
            grazing,
            coverage,
            residual_mean,
            residual_max,
            merged_parameters,
            merged_thresholds,
        )
        write_verification_report(staging, report)
        write_json(
            staging / "run_manifest.json",
            {
                "schema_version": SCHEMA_VERSION,
                "dataset_id": dataset.manifest.get("dataset_id"),
                "generator_seed": dataset.manifest.get("generator_seed"),
                "run_mode": "full",
                "parameters": merged_parameters,
                "thresholds": merged_thresholds,
                "views": [
                    {
                        "view_id": view.view_id,
                        "clear_image": f"views/{view.view_id}_clear.png",
                        "ssim_image": f"views/{view.view_id}_ssim.png",
                    }
                    for view in dataset.views
                ],
                "state": "state/surface_state.npz",
                "report": "reports/verification_report.json",
            },
        )
        write_json(
            staging / "texture_manifest.json",
            {
                "schema_version": SCHEMA_VERSION,
                "model_texture": "simulator/surface_atlas.png",
                "road_texture": "simulator/road_surface.png",
                "facility_texture": "simulator/facility_surface.png",
                "atlas_size": [layout.width, layout.height],
                "world_bounds": [
                    [layout.world_x_min, layout.world_y_min, 0.0],
                    [layout.world_x_max, layout.world_y_max, 0.0],
                ],
                "encoding": "sRGB 8-bit PNG",
            },
        )
    _notify(progress, "done", status=report["status"])
    return report


def incremental_recompute(
    dataset_path: str | Path,
    baseline_output: str | Path,
    output_dir: str | Path,
    *,
    view_id: str,
    image_path: str | Path | None = None,
    camera_payload: dict[str, Any] | None = None,
    thresholds: dict[str, Any] | None = None,
    parameters: dict[str, Any] | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    baseline = Path(baseline_output)
    state_file = _state_paths(baseline)["npz"]
    run_state_file = _state_paths(baseline)["run"]
    report_file = baseline / "reports" / "verification_report.json"
    stain_completion_file = baseline / "surface" / "stain_completion.json"
    required = [state_file, run_state_file, report_file, stain_completion_file]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        fail(
            "E_INCREMENTAL_BASE",
            "Incremental baseline is incomplete",
            files=missing,
        )
    run_state = read_json(run_state_file)
    base_report = read_json(report_file)
    base_stain_completion = read_json(stain_completion_file)
    state = np.load(state_file, allow_pickle=False)
    dataset = load_dataset(
        dataset_path,
        image_overrides={view_id: Path(image_path)} if image_path is not None else None,
        camera_overrides={view_id: camera_payload} if camera_payload is not None else None,
    )
    view_ids = [view.view_id for view in dataset.views]
    if view_ids != list(run_state.get("view_ids", [])):
        fail(
            "E_INCREMENTAL_BASE",
            "Dataset views do not match the baseline state",
            files=[str(dataset.root / "manifest.json"), str(run_state_file)],
        )
    if view_id not in view_ids:
        fail(
            "E_INCREMENTAL_BASE",
            f"Unknown view id {view_id!r}",
            files=[str(dataset.root / "manifest.json")],
        )
    target_index = view_ids.index(view_id)
    for view in dataset.views:
        if view.view_id == view_id:
            continue
        current_signature = camera_signature(dataset, view)
        if current_signature != run_state.get("signatures", {}).get(view.view_id):
            fail(
                "E_INCREMENTAL_BASE",
                f"View {view.view_id} changed; only the requested view may change",
                files=[str(view.image_path), str(view.camera_path)],
            )
    base_parameters = dict(run_state.get("parameters", DEFAULT_PARAMETERS))
    if parameters:
        requested = _merge_options(base_parameters, parameters)
        if requested != base_parameters:
            fail(
                "E_INCREMENTAL_BASE",
                "Processing-parameter changes require a full run",
                files=[str(run_state_file)],
            )
    merged_parameters = base_parameters
    merged_thresholds = _merge_options(
        dict(run_state.get("thresholds", DEFAULT_THRESHOLDS)), thresholds
    )
    files = [str(view.image_path) for view in dataset.views]
    layout = dataset.layout
    target = dataset.views[target_index]

    old_valid = state["valid"][target_index].astype(bool)
    new_obs, new_valid, new_residual, changed_summary = surface_observations(
        layout,
        [target.camera],
        [target.image.astype(np.float64) / 255.0],
    )
    affected = old_valid | new_valid[0]
    observations = state["observations"].copy()
    valid = state["valid"].astype(bool).copy()
    residual = state["residual"].copy()
    observations[target_index] = new_obs[0]
    valid[target_index] = new_valid[0]
    residual[target_index] = new_residual[0]
    coverage, residual_mean, residual_max = _coverage_and_residuals(valid, residual)
    holes = coverage == 0
    if np.any(holes):
        fail(
            "E_SURFACE_HOLE",
            "Incremental update produced surface pixels without coverage",
            files=files,
            details={
                "hole_pixels": int(holes.sum()),
                "sample_surface_xy": _coords_from_atlas_mask(holes),
            },
        )
    ensure_finite("coverage", coverage.astype(np.float64), files)
    ensure_finite("reprojection residual", residual_mean, files)
    grazing = state["grazing"].copy()
    grazing[target_index] = camera_grazing_maps(layout, [target.camera])[0]
    halo = max(
        4,
        int(merged_parameters["incremental_halo"]),
        int(merged_parameters["edge_band_radius"]) + 2,
    )
    restore_region = dilate(affected, halo)
    edge_region = dilate(
        restore_region, int(merged_parameters["edge_band_radius"])
    )
    _notify(
        progress,
        "incremental_observations",
        affected_pixels=int(affected.sum()),
        changed_view=view_id,
    )

    new_decomposition = decompose_multiview(
        observations,
        valid,
        grazing,
        outlier_k=float(merged_parameters["diffuse_outlier_k"]),
        outlier_floor=float(merged_parameters["diffuse_outlier_floor"]),
        specular_threshold=float(merged_thresholds["specular_residual_luma"]),
        local_radius=int(merged_parameters["specular_local_radius"]),
        local_floor=float(merged_parameters["specular_local_floor"]),
    )
    diffuse = state["diffuse_raw"].copy()
    diffuse[restore_region] = new_decomposition["diffuse"][restore_region]
    specular_masks = state["specular_masks"].astype(bool).copy()
    specular_masks[:, restore_region] = new_decomposition["specular_masks"][
        :, restore_region
    ]
    specular_strength = new_decomposition["specular_strength"]

    marking_labels, _, projected_markings = fuse_marking_labels(
        [view.camera for view in dataset.views],
        [view.marking_mask for view in dataset.views],
        layout,
    )
    stain_mask, _, projected_stains = fuse_stain_mask(
        [view.camera for view in dataset.views],
        [view.stain_mask for view in dataset.views],
        layout,
    )
    fused_conflict = stain_mask & (marking_labels > 0)
    fused_conflict_pixels = int(fused_conflict.sum())
    if fused_conflict_pixels:
        stain_mask = stain_mask & ~fused_conflict
    marking_exclusion = marking_labels > 0
    if np.any(marking_exclusion):
        specular_masks &= ~marking_exclusion[None, :, :]
        specular_strength = np.where(
            np.any(specular_masks, axis=0),
            specular_strength,
            0.0,
        )
    surface_specular_mask = np.any(specular_masks, axis=0)

    edge_full = restore_marking_edges(
        diffuse,
        marking_labels,
        radius=int(merged_parameters["edge_band_radius"]),
        blend=float(merged_parameters["edge_guided_blend"]),
    )[0]
    baseline_diffuse = state["diffuse_raw"]
    baseline_labels = state["marking_labels"].astype(np.uint8)
    baseline_stain = state["stain_mask"].astype(bool)
    baseline_edge = restore_marking_edges(
        baseline_diffuse,
        baseline_labels,
        radius=int(merged_parameters["edge_band_radius"]),
        blend=float(merged_parameters["edge_guided_blend"]),
    )[0]
    baseline_final = state["final_surface"]
    pre_baseline = baseline_final.copy()
    pre_baseline[~baseline_stain] = baseline_edge[~baseline_stain]

    stain_region_map, stain_region_count = connected_components(
        stain_mask.astype(bool)
    )
    active_stain = np.zeros_like(stain_mask, dtype=bool)
    active_region_ids: list[int] = []
    search_margin = (
        int(merged_parameters["donor_search_radius"])
        + int(merged_parameters["patch_size"])
    )
    height, width = layout.height, layout.width
    for region_id in range(1, stain_region_count + 1):
        region = stain_region_map == region_id
        if not np.any(region):
            continue
        ys, xs = np.nonzero(region)
        y0 = max(0, int(ys.min()) - search_margin)
        y1 = min(height, int(ys.max()) + search_margin + 1)
        x0 = max(0, int(xs.min()) - search_margin)
        x1 = min(width, int(xs.max()) + search_margin + 1)
        nearby = edge_region[y0:y1, x0:x1]
        if np.any(nearby):
            active_stain |= region
            active_region_ids.append(region_id)
    if np.any(active_stain):
        synth_surface, new_stain_records = synthesize_stain_regions(
            edge_full,
            stain_mask,
            marking_labels,
            patch_size=int(merged_parameters["patch_size"]),
            donor_search_radius=int(merged_parameters["donor_search_radius"]),
            donor_stride=int(merged_parameters["donor_stride"]),
            color_weight=float(merged_parameters["patch_color_weight"]),
            label_weight=float(merged_parameters["patch_label_weight"]),
            orientation_weight=float(merged_parameters["patch_orientation_weight"]),
            distance_weight=float(merged_parameters["patch_distance_weight"]),
            active_mask=active_stain,
        )
    else:
        synth_surface = edge_full.copy()
        new_stain_records = []
    pre_new = edge_full.copy()
    inactive_stain = stain_mask & ~active_stain
    if np.any(inactive_stain):
        pre_new[inactive_stain] = pre_baseline[inactive_stain]
    if np.any(active_stain):
        pre_new[active_stain] = synth_surface[active_stain]

    sharpen_gain = float(merged_parameters["surface_sharpen_gain"])
    final_surface = pre_new.copy()
    if sharpen_gain > 0.0:
        detail = pre_new - box_filter(pre_new, 1)
        sharpen_region = ~stain_mask & (marking_labels == 0)
        final_surface[sharpen_region] = np.clip(
            pre_new[sharpen_region] + sharpen_gain * detail[sharpen_region],
            0.0,
            1.0,
        )
    if not np.all(np.isfinite(final_surface)):
        fail("E_NUMERIC", "Incremental surface contains non-finite values", files=files)

    changed_surface = (
        np.any(np.abs(final_surface - baseline_final) > 1e-12, axis=-1)
        | edge_region
        | active_stain
    )
    affected_views: list[str] = []
    for view in dataset.views:
        if view.view_id == view_id or np.any(valid[view.index] & changed_surface):
            affected_views.append(view.view_id)

    baseline_records = {
        record["view_id"]: record for record in base_report.get("views", [])
    }
    existing_stain_records = {
        int(record["region_id"]): record
        for record in base_stain_completion.get("regions", [])
    }
    for record in new_stain_records:
        existing_stain_records[int(record["region_id"])] = record
    stain_records = []
    present_region_ids = set(int(value) for value in np.unique(stain_region_map) if value > 0)
    for region_id in sorted(present_region_ids):
        if region_id in existing_stain_records:
            stain_records.append(existing_stain_records[region_id])
        elif int(region_id) in active_region_ids:
            stain_records.append(
                {
                    "region_id": int(region_id),
                    "pixel_count": int(np.sum(stain_region_map == region_id)),
                    "bbox": None,
                    "residual": 0.0,
                    "observed_difference": 0.0,
                    "source_positions": [],
                    "fallback": True,
                }
            )

    observations_luma = grayscale(observations)
    diffuse_luma = grayscale(diffuse)
    view_records: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    clear_images: dict[str, np.ndarray] = {}
    ssim_images: dict[str, np.ndarray] = {}
    for view in dataset.views:
        if view.view_id in affected_views:
            record, clear, local_ssim, view_failures = _compute_view_metrics(
                view=view,
                layout=layout,
                final_surface=final_surface,
                diffuse_luma=diffuse_luma,
                specular_masks=specular_masks,
                valid_atlas=valid,
                observations_luma=observations_luma,
                marking_names=dataset.marking_names,
                projected_markings=projected_markings[view.index],
                projected_stains=projected_stains[view.index],
                thresholds=merged_thresholds,
                ssim_radius=int(merged_parameters["ssim_window"]) // 2,
                view_sharpen_gain=float(merged_parameters["view_sharpen_gain"]),
            )
            view_records.append(record)
            failures.extend(view_failures)
            clear_images[view.view_id] = clear
            ssim_images[view.view_id] = local_ssim
        else:
            view_records.append(dict(baseline_records[view.view_id]))

    recomputed_view_ids = set(affected_views)
    kept_failures = [
        failure
        for failure in base_report.get("failures", [])
        if not any(
            failure_view in recomputed_view_ids
            for failure_view in failure.get("view_ids", [])
        )
    ]
    failures = kept_failures + failures
    mean_residual_value = float(residual_mean[coverage > 0].mean())
    if mean_residual_value > merged_thresholds["mean_reprojection_residual_px"]:
        add_failure(
            failures,
            "mean_reprojection_residual",
            view_ids,
            _coords_from_atlas_mask(
                residual_mean > merged_thresholds["mean_reprojection_residual_px"]
            ),
            mean_residual_value,
            merged_thresholds["mean_reprojection_residual_px"],
            files,
        )
    maximum_residual_value = float(residual_max.max())
    if maximum_residual_value > merged_thresholds["max_reprojection_residual_px"]:
        add_failure(
            failures,
            "max_reprojection_residual",
            view_ids,
            _coords_from_atlas_mask(
                residual_max > merged_thresholds["max_reprojection_residual_px"]
            ),
            maximum_residual_value,
            merged_thresholds["max_reprojection_residual_px"],
            files,
        )
    under_coverage = (coverage > 0) & (
        coverage < merged_thresholds["min_view_coverage"]
    )
    if np.any(under_coverage):
        add_failure(
            failures,
            "view_coverage_below_min",
            view_ids,
            _coords_from_atlas_mask(under_coverage),
            float(coverage[under_coverage].min()),
            merged_thresholds["min_view_coverage"],
            files,
        )

    projection_summary = list(base_report.get("projection", {}).get("views", []))
    if projection_summary:
        projection_summary[target_index] = changed_summary[0]
    affected_coords = np.argwhere(affected)
    affected_bbox = (
        [
            int(affected_coords[:, 1].min()),
            int(affected_coords[:, 0].min()),
            int(affected_coords[:, 1].max()),
            int(affected_coords[:, 0].max()),
        ]
        if len(affected_coords)
        else None
    )
    incremental_info = {
        "changed_view": view_id,
        "affected_surface_pixels": int(affected.sum()),
        "affected_surface_bbox": affected_bbox,
        "recomputed_surface_pixels": int(changed_surface.sum()),
        "reused_surface_pixels": int(changed_surface.size - changed_surface.sum()),
        "affected_views": affected_views,
        "recomputed_stain_region_ids": sorted(active_region_ids),
        "observation_cache_updated_views": [view_id],
    }
    report = build_verification_report(
        dataset_id=str(dataset.manifest.get("dataset_id", dataset.root.name)),
        seed=int(dataset.manifest.get("generator_seed", 0)),
        thresholds=merged_thresholds,
        parameters=merged_parameters,
        projection_summary=projection_summary,
        coverage=coverage,
        residual_mean=residual_mean,
        residual_max=residual_max,
        surface_specular_mask=surface_specular_mask,
        view_records=view_records,
        stain_records=stain_records,
        failures=failures,
        run_mode="incremental",
        incremental=incremental_info,
    )
    report["fused_mask_conflict_pixels"] = fused_conflict_pixels

    with atomic_output(Path(output_dir)) as staging:
        _write_surface_artifacts(
            staging,
            layout,
            [view.view_id for view in dataset.views],
            projection_summary,
            observations,
            valid,
            residual,
            coverage,
            residual_mean,
            residual_max,
            diffuse,
            specular_masks,
            surface_specular_mask,
            specular_strength,
            marking_labels,
            stain_mask,
            edge_full - diffuse,
            edge_full,
            final_surface,
            stain_records,
        )
        for view in dataset.views:
            view_dir = staging / "views"
            view_dir.mkdir(parents=True, exist_ok=True)
            if view.view_id in affected_views:
                save_png(
                    view_dir / f"{view.view_id}_clear.png",
                    np.rint(clear_images[view.view_id] * 255.0),
                )
                save_png(
                    view_dir / f"{view.view_id}_ssim.png",
                    np.rint(np.clip(ssim_images[view.view_id], 0.0, 1.0) * 255.0),
                )
            else:
                shutil.copyfile(
                    baseline / "views" / f"{view.view_id}_clear.png",
                    view_dir / f"{view.view_id}_clear.png",
                )
                shutil.copyfile(
                    baseline / "views" / f"{view.view_id}_ssim.png",
                    view_dir / f"{view.view_id}_ssim.png",
                )
        _save_state(
            staging,
            dataset,
            observations,
            valid,
            residual,
            diffuse,
            final_surface,
            marking_labels,
            stain_mask.astype(np.uint8),
            specular_masks,
            grazing,
            coverage,
            residual_mean,
            residual_max,
            merged_parameters,
            merged_thresholds,
        )
        write_verification_report(staging, report)
        write_json(staging / "incremental_report.json", incremental_info)
        write_json(
            staging / "run_manifest.json",
            {
                "schema_version": SCHEMA_VERSION,
                "dataset_id": dataset.manifest.get("dataset_id"),
                "generator_seed": dataset.manifest.get("generator_seed"),
                "run_mode": "incremental",
                "changed_view": view_id,
                "affected_views": affected_views,
                "parameters": merged_parameters,
                "thresholds": merged_thresholds,
                "state": "state/surface_state.npz",
                "report": "reports/verification_report.json",
            },
        )
        write_json(
            staging / "texture_manifest.json",
            {
                "schema_version": SCHEMA_VERSION,
                "model_texture": "simulator/surface_atlas.png",
                "road_texture": "simulator/road_surface.png",
                "facility_texture": "simulator/facility_surface.png",
                "atlas_size": [layout.width, layout.height],
                "world_bounds": [
                    [layout.world_x_min, layout.world_y_min, 0.0],
                    [layout.world_x_max, layout.world_y_max, 0.0],
                ],
                "encoding": "sRGB 8-bit PNG",
            },
        )
    _notify(
        progress,
        "done",
        status=report["status"],
        affected_views=affected_views,
    )
    return report


def verify_incremental(
    incremental_output: str | Path, full_output: str | Path
) -> dict[str, Any]:
    incremental = load_npy(
        Path(incremental_output) / "surface" / "restored_surface.npy"
    )
    full = load_npy(Path(full_output) / "surface" / "restored_surface.npy")
    if incremental.shape != full.shape:
        fail("E_SCHEMA", "Incremental/full surface shapes differ")
    difference = np.abs(
        incremental.astype(np.float64) - full.astype(np.float64)
    )
    incremental_root = Path(incremental_output)
    full_root = Path(full_output)
    view_differences: dict[str, float] = {}
    for clear_path in sorted((incremental_root / "views").glob("*_clear.png")):
        full_path = full_root / "views" / clear_path.name
        if not full_path.exists():
            view_differences[clear_path.stem] = float("inf")
            continue
        first = load_rgb(clear_path).astype(np.float64)
        second = load_rgb(full_path).astype(np.float64)
        view_differences[clear_path.stem] = float(
            np.max(np.abs(first - second)) if first.shape == second.shape else np.inf
        )
    incremental_report = read_json(
        incremental_root / "reports" / "verification_report.json"
    )
    full_report = read_json(full_root / "reports" / "verification_report.json")
    report_differences: list[str] = []

    def compare(first: Any, second: Any, path: str) -> None:
        if isinstance(first, dict) and isinstance(second, dict):
            for key in sorted(set(first) | set(second)):
                compare(first.get(key), second.get(key), f"{path}.{key}")
            return
        if isinstance(first, list) and isinstance(second, list):
            if len(first) != len(second):
                report_differences.append(f"{path}: length {len(first)} != {len(second)}")
                return
            for index, (left, right) in enumerate(zip(first, second, strict=True)):
                compare(left, right, f"{path}[{index}]")
            return
        if isinstance(first, (int, float)) and isinstance(second, (int, float)):
            if not np.isclose(float(first), float(second), rtol=0.0, atol=1e-9):
                report_differences.append(
                    f"{path}: {float(first)!r} != {float(second)!r}"
                )
            return
        if first != second:
            report_differences.append(f"{path}: {first!r} != {second!r}")

    for key in ("run_mode", "incremental"):
        incremental_report.pop(key, None)
        full_report.pop(key, None)
    compare(incremental_report, full_report, "$")
    view_ok = all(value <= 1.0 for value in view_differences.values())
    result = {
        "ok": bool(
            not np.any(difference > 1.0 / 255.0)
            and view_ok
            and not report_differences
        ),
        "max_abs_difference": float(np.max(difference)),
        "mismatch_pixels": int(np.count_nonzero(difference > 1.0 / 255.0)),
        "view_max_abs_difference": view_differences,
        "mismatched_views": [
            view_id
            for view_id, value in view_differences.items()
            if value > 1.0
        ],
        "report_differences": report_differences[:50],
    }
    write_json(incremental_root / "incremental_consistency.json", result)
    return result
