"""End-to-end deterministic cascade shadow pipeline."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .allocation import allocate_budgets, compute_screen_statistics
from .cache import CascadeCache, cascade_cache_key
from .cascade import build_split_distribution, compute_split_plan, trajectory_split_table
from .config import AppConfig, config_to_dict
from .diagnostics import build_diagnostic_report, build_text_grids, write_diagnostic_overlay
from .io_utils import (
    ensure_dir,
    normalize_image,
    save_npz,
    write_csv,
    write_json,
    write_png,
    write_text,
)
from .light import build_all_light_cascades
from .math3d import world_from_pixel
from .raster import RasterProjection, rasterize_scene
from .scene import Scene, build_scene, write_scene_summary
from .shadow import composite_shadow, compute_seam_report, shade_frame
from .snapshot import SnapshotStore


@dataclass
class PipelineOutput:
    config: AppConfig
    scene: Scene
    frame_index: int
    output_dir: Path
    plan: Any
    allocation: Any
    light_cascades: list[Any]
    camera_depth: np.ndarray
    camera_color: np.ndarray
    camera_normal: np.ndarray
    world_positions: np.ndarray
    final_shadow: np.ndarray
    factors: list[np.ndarray]
    weights: np.ndarray
    base_rgb: np.ndarray
    final_rgb: np.ndarray
    seam_report: Any
    grids: dict[str, Any]
    diagnostic_text: str
    cache: CascadeCache
    run_cache_stats: dict[str, Any]
    report: dict[str, Any]
    snapshot_version: str | None = None


def resolve_frame_index(config: AppConfig, scene: Scene, requested: int | str | None = None) -> int:
    value = config.frame_index if requested is None else requested
    if isinstance(value, str):
        if value == "key":
            return int(scene.key_frame_index)
        return int(value)
    return int(value)


def _write_shadow_images(output_dir: Path, output: PipelineOutput | None = None,
                         light_cascades: list[Any] | None = None,
                         factors: list[np.ndarray] | None = None) -> None:
    maps_dir = ensure_dir(output_dir / "shadow_maps")
    lights = light_cascades if light_cascades is not None else output.light_cascades  # type: ignore[union-attr]
    pcf_factors = factors if factors is not None else output.factors  # type: ignore[union-attr]
    for light in lights:
        depth_map = light.depth_map
        assert depth_map is not None
        finite = depth_map[np.isfinite(depth_map)]
        depth_low = float(np.min(finite)) if finite.size else 0.0
        depth_high = float(np.max(finite)) if finite.size else 1.0
        write_png(
            maps_dir / f"cascade_{light.cascade_id}_depth.png",
            normalize_image(depth_map, depth_low, depth_high),
        )
        np.save(maps_dir / f"cascade_{light.cascade_id}_depth.npy", depth_map)
        write_png(
            maps_dir / f"cascade_{light.cascade_id}_pcf.png",
            normalize_image(pcf_factors[light.cascade_id], 0.0, 1.0),
        )
        np.save(maps_dir / f"cascade_{light.cascade_id}_pcf.npy", pcf_factors[light.cascade_id])


def run_pipeline(
    config: AppConfig,
    *,
    scene: Scene | None = None,
    frame_index: int | str | None = None,
    output_dir: str | Path | None = None,
    cache: CascadeCache | None = None,
    snapshot_store: SnapshotStore | None = None,
    save_snapshot: bool = False,
    write_scene_input: bool = True,
) -> PipelineOutput:
    if scene is None:
        scene = build_scene(int(config.seed))
    frame_id = resolve_frame_index(config, scene, frame_index)
    if frame_id < 0 or frame_id >= len(scene.track.frames):
        raise IndexError(f"frame_index={frame_id} is outside 0..{len(scene.track.frames) - 1}")
    frame = scene.track.frames[frame_id]

    output_path = ensure_dir(output_dir if output_dir is not None else config.output_dir)
    maps_dir = ensure_dir(output_path / "shadow_maps")
    write_json(output_path / "config.resolved.json", config_to_dict(config))

    if write_scene_input:
        scene.save(output_path / "scene_input")
        write_scene_summary(scene, output_path / "scene_input")

    trajectory_rows = trajectory_split_table(scene, config)
    write_csv(output_path / "trajectory_split.csv", trajectory_rows)

    camera_basis = frame.basis()
    camera_projection = RasterProjection(
        camera_basis,
        config.render.width,
        config.render.height,
        config.render.fov_y_deg,
        near=float(frame.near),
    )
    camera_raster = rasterize_scene(
        scene,
        camera_projection,
        clear_color=config.render.clear_color,
        want_attributes=True,
    )
    depth_distribution = build_split_distribution(scene, frame, camera_raster.depth)
    plan = compute_split_plan(
        scene,
        frame,
        config.render,
        config.cascades,
        distribution=depth_distribution,
        sample_source="camera_depth_buffer_plus_tea_samples",
    )
    write_csv(output_path / "split_table.csv", plan.table_rows())
    write_csv(output_path / "transition_bands.csv", plan.band_rows())
    write_json(output_path / "split_plan.json", {
        "frame_index": plan.frame_index,
        "frame_phase": plan.frame_phase,
        "sample_source": plan.sample_source,
        "boundaries": [float(v) for v in plan.boundaries],
        "depth_min": plan.depth_min,
        "depth_max": plan.depth_max,
        "requested_count": plan.requested_count,
        "active_count": plan.active_count,
        "notes": plan.notes,
        "rows": plan.table_rows(),
        "bands": plan.band_rows(),
    })
    pixel_y, pixel_x = np.mgrid[0 : config.render.height, 0 : config.render.width]
    depth_for_reconstruction = np.where(
        np.isfinite(camera_raster.depth), camera_raster.depth, float(frame.near)
    )
    world_positions = world_from_pixel(
        pixel_x.astype(np.float64),
        pixel_y.astype(np.float64),
        depth_for_reconstruction,
        camera_basis,
        config.render.width,
        config.render.height,
        config.render.fov_y_deg,
    )

    tea_centers = np.asarray([record["center"] for record in scene.tea_distribution], dtype=np.float64)
    tea_depths = camera_basis.coordinates(tea_centers)[:, 2]
    screen_stats = compute_screen_statistics(camera_raster.depth, plan, detail_depths=tea_depths)
    geometry_lights = build_all_light_cascades(
        plan,
        camera_basis,
        config.render,
        config.light,
        [int(config.cascades.min_resolution)] * len(plan.rows),
    )
    allocation = allocate_budgets(
        plan,
        screen_stats,
        [light.side for light in geometry_lights],
        config.render,
        config.cascades,
        detail_depths=tea_depths,
    )
    resolutions = [item.resolution for item in allocation.items]
    light_cascades = build_all_light_cascades(
        plan, camera_basis, config.render, config.light, resolutions
    )

    active_cache = cache if cache is not None else CascadeCache()
    run_rerasterized: list[int] = []
    run_reused: list[int] = []
    for light, row in zip(light_cascades, plan.rows):
        key = cascade_cache_key(config, scene, frame_id, row, light, light.resolution)
        entry = active_cache.get(key)
        if entry is not None and entry.depth_map.shape == (light.resolution, light.resolution):
            light.depth_map = entry.depth_map
            active_cache.record(row.cascade_id, key, light.resolution, entry.depth_map, reused=True)
            run_reused.append(row.cascade_id)
        else:
            light_projection = RasterProjection(
                light.basis,
                light.resolution,
                light.resolution,
                ortho_bounds=light.bounds_tuple(),
            )
            depth_map = rasterize_scene(scene, light_projection)
            light.depth_map = depth_map
            active_cache.record(row.cascade_id, key, light.resolution, depth_map, reused=False)
            run_rerasterized.append(row.cascade_id)

    final_shadow, factors, weights = composite_shadow(
        camera_raster.depth,
        world_positions,
        camera_raster.normal,
        plan,
        light_cascades,
        config.render,
        config.light,
        int(config.seed),
    )
    base_rgb, final_rgb = shade_frame(
        camera_raster.color,
        camera_raster.normal,
        camera_raster.depth,
        final_shadow,
        config.light,
        config.render,
    )
    seam_report = compute_seam_report(
        plan, factors, final_shadow, camera_raster.depth, config.seams
    )
    grids = build_text_grids(camera_raster.depth, weights, seam_report, plan, config)
    run_cache_stats = {
        "rerasterized_cascades": run_rerasterized,
        "reused_cascades": run_reused,
        "cache_entries": len(active_cache.entries),
    }
    diagnostic_text = build_diagnostic_report(
        config,
        scene.depth_samples,
        plan,
        allocation,
        seam_report,
        grids,
        incremental_info=run_cache_stats,
    )

    write_csv(output_path / "allocation_table.csv", allocation.table_rows())
    write_csv(output_path / "seam_metrics.csv", seam_report.metrics)
    write_json(output_path / "seam_metrics.json", {"metrics": seam_report.metrics})
    write_json(output_path / "seam_violations.json", {"violations": seam_report.violations})
    write_text(output_path / "diagnostic.txt", diagnostic_text)
    write_text(
        output_path / "diagnostic_grid.txt",
        "COVERAGE GRID\n" + grids["coverage_grid"] + "\n\nSEAM GRID\n" + grids["seam_grid"] + "\n",
    )
    write_diagnostic_overlay(
        output_path / "diagnostic_overlay.png",
        camera_raster.depth,
        weights,
        seam_report,
        config,
    )
    write_png(output_path / "camera_base.png", base_rgb)
    write_png(output_path / "frame_shadow.png", final_rgb)
    write_png(output_path / "shadow_factor.png", normalize_image(final_shadow, 0.0, 1.0))
    save_npz(output_path / "final_shadow.npz", final_shadow=final_shadow, weights=weights)
    _write_shadow_images(output_path, light_cascades=light_cascades, factors=factors)
    write_json(output_path / "cache_manifest.json", {"entries": active_cache.manifest()})

    all_seams_pass = not seam_report.violations
    report: dict[str, Any] = {
        "seed": int(config.seed),
        "frame_index": frame_id,
        "frame_phase": frame.phase,
        "output_dir": str(output_path),
        "config_hash": SnapshotStore.fingerprint(config),
        "split": {
            "requested_count": plan.requested_count,
            "active_count": plan.active_count,
            "boundaries": [float(v) for v in plan.boundaries],
            "rows": plan.table_rows(),
            "bands": plan.band_rows(),
            "notes": plan.notes,
        },
        "allocation": {
            "mode": allocation.budget_mode,
            "total_budget_pixels": allocation.total_budget_pixels,
            "used_budget_pixels": allocation.used_budget_pixels,
            "remaining_budget_pixels": allocation.remaining_budget_pixels,
            "recycled_budget_pixels": allocation.recycled_budget_pixels,
            "items": allocation.table_rows(),
            "notes": allocation.notes,
        },
        "seam_summary": {
            "all_pass": all_seams_pass,
            "violation_count": len(seam_report.violations),
            "metrics": seam_report.metrics,
            "violations": seam_report.violations,
        },
        "diagnostic_grid": {
            "cols": grids["cols"],
            "rows": grids["rows"],
            "hotspot_cell_count": len(grids["hotspot_cells"]),
            "hotspot_cells": grids["hotspot_cells"],
        },
        "cache": run_cache_stats,
        "outputs": {
            "split_table": "split_table.csv",
            "allocation_table": "allocation_table.csv",
            "seam_metrics": "seam_metrics.json",
            "diagnostic": "diagnostic.txt",
            "frame_shadow": "frame_shadow.png",
            "shadow_maps_dir": "shadow_maps",
            "trajectory_split": "trajectory_split.csv",
        },
        "declared_pixel_tolerance": 1e-6,
    }
    write_json(output_path / "pipeline_report.json", report)

    snapshot_version: str | None = None
    if save_snapshot:
        store = snapshot_store or SnapshotStore(config.snapshot_store)
        snapshot = store.save_from_output(config, output_path)
        snapshot_version = snapshot.version_id
        report["snapshot_version"] = snapshot_version
        report["snapshot_reused"] = snapshot.reused
        write_json(output_path / "pipeline_report.json", report)
        if snapshot.path != output_path:
            write_json(snapshot.path / "pipeline_report.json", report)

    return PipelineOutput(
        config=config,
        scene=scene,
        frame_index=frame_id,
        output_dir=output_path,
        plan=plan,
        allocation=allocation,
        light_cascades=light_cascades,
        camera_depth=camera_raster.depth,
        camera_color=camera_raster.color,
        camera_normal=camera_raster.normal,
        world_positions=world_positions,
        final_shadow=final_shadow,
        factors=factors,
        weights=weights,
        base_rgb=base_rgb,
        final_rgb=final_rgb,
        seam_report=seam_report,
        grids=grids,
        diagnostic_text=diagnostic_text,
        cache=active_cache,
        run_cache_stats=run_cache_stats,
        report=report,
        snapshot_version=snapshot_version,
    )
