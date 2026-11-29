"""End-to-end rendering, analysis, edit invalidation, and verification."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .analysis import ViewAnalysis, analyze_view, load_reference
from .cache import CacheEntrySet, build_cache_entries
from .edits import AppliedEdit, apply_edit, load_edit
from .errors import E_REFERENCE_MISSING, fail
from .geometry import GBuffer, Geometry, build_gbuffer
from .indirect import evaluate_indirect_irradiance
from .probes import ProbeGrid
from .render import (
    ViewRender,
    compose_view,
    direct_lighting_for_gbuffer,
)
from .scene import Scene, scene_reference_path


@dataclass
class RenderState:
    scene: Scene
    geometry: Geometry
    gbuffers: dict[str, GBuffer]
    cache: CacheEntrySet
    probes: ProbeGrid
    views: dict[str, ViewRender]
    mesh_ids: list[str]


def build_render_state(scene: Scene) -> RenderState:
    geometry = Geometry(scene)
    gbuffers = {
        camera.id: build_gbuffer(scene, camera, geometry) for camera in scene.cameras
    }
    mesh_ids = [mesh.id for mesh in scene.meshes]
    cache = build_cache_entries(scene, geometry, gbuffers, mesh_ids)
    probes = ProbeGrid(scene, geometry)
    views: dict[str, ViewRender] = {}
    for camera in scene.cameras:
        gbuffer = gbuffers[camera.id]
        direct = direct_lighting_for_gbuffer(scene, geometry, gbuffer, camera)
        views[camera.id] = compose_view(
            scene,
            camera,
            geometry,
            gbuffer,
            cache,
            probes,
            direct_linear=direct,
        )
    return RenderState(
        scene=scene,
        geometry=geometry,
        gbuffers=gbuffers,
        cache=cache,
        probes=probes,
        views=views,
        mesh_ids=mesh_ids,
    )


def analyze_state(
    state: RenderState,
    require_reference: bool = True,
) -> dict[str, ViewAnalysis]:
    analyses: dict[str, ViewAnalysis] = {}
    for camera in state.scene.cameras:
        path = scene_reference_path(state.scene, camera)
        if path is None or not path.exists():
            if require_reference:
                fail(
                    E_REFERENCE_MISSING,
                    f"$.cameras.{camera.id}.reference",
                    f"Reference path-traced image is missing for view {camera.id}",
                )
            continue
        reference = load_reference(path, *state.scene.resolution)
        analyses[camera.id] = analyze_view(
            state.scene,
            state.gbuffers[camera.id],
            camera.id,
            state.views[camera.id].final_display,
            reference,
        )
    return analyses


def _point_aabb_distance(point: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> float:
    delta = np.maximum(np.maximum(lower - point, point - upper), 0.0)
    return float(np.linalg.norm(delta))


def _material_boxes(scene: Scene, material_id: str) -> list[tuple[np.ndarray, np.ndarray]]:
    boxes = []
    for mesh in scene.meshes:
        if mesh.material_id == material_id:
            boxes.append(mesh.bounds())
    return boxes


def _distance_to_boxes(
    point: np.ndarray,
    boxes: list[tuple[np.ndarray, np.ndarray]],
) -> float:
    if not boxes:
        return float("inf")
    return min(_point_aabb_distance(point, lower, upper) for lower, upper in boxes)


def _view_material_visible(
    scene: Scene,
    gbuffer: GBuffer,
    material_id: str,
) -> bool:
    for mesh_index, mesh in enumerate(scene.meshes):
        if mesh.material_id == material_id and np.any(gbuffer.mesh_index == mesh_index):
            return True
    return False


def _recompute_probes(
    state: RenderState,
    edited_scene: Scene,
    edited_geometry: Geometry,
    candidate_indices: list[int],
) -> set[int]:
    if not candidate_indices:
        return set()
    dims = state.probes.dims
    grid_indices = []
    for flat in candidate_indices:
        iz = flat % dims[2]
        rest = flat // dims[2]
        iy = rest % dims[1]
        ix = rest // dims[1]
        grid_indices.append((ix, iy, iz))
    valid_pairs = [
        (flat, index)
        for flat, index in zip(candidate_indices, grid_indices)
        if state.probes.valid[index]
    ]
    if not valid_pairs:
        return set()
    positions = np.array(
        [state.probes.positions[index] for _, index in valid_pairs],
        dtype=np.float64,
    )
    normals = np.tile(np.array([0.0, 1.0, 0.0]), (len(valid_pairs), 1))
    seeds = np.array(
        [state.probes.seeds[index] for _, index in valid_pairs],
        dtype=np.int64,
    )
    values = evaluate_indirect_irradiance(
        edited_scene,
        edited_geometry,
        positions,
        normals,
        seeds,
        edited_scene.probe_directions,
    )
    changed: set[int] = set()
    for local_index, (flat, index) in enumerate(valid_pairs):
        old = state.probes.irradiance[index]
        new = values[local_index]
        if not np.array_equal(old, new):
            state.probes.irradiance[index] = new
            changed.add(flat)
    return changed


def _recompute_cache(
    state: RenderState,
    edited_scene: Scene,
    edited_geometry: Geometry,
    candidate_entry_indices: list[int],
) -> set[int]:
    if not candidate_entry_indices:
        return set()
    entries = [state.cache.entries[index] for index in candidate_entry_indices]
    positions = np.array([entry.position for entry in entries], dtype=np.float64)
    normals = np.array([entry.normal for entry in entries], dtype=np.float64)
    seeds = np.array([entry.seed for entry in entries], dtype=np.int64)
    values = evaluate_indirect_irradiance(
        edited_scene,
        edited_geometry,
        positions,
        normals,
        seeds,
        edited_scene.cache_directions,
    )
    changed: set[int] = set()
    for local_index, cache_index in enumerate(candidate_entry_indices):
        entry = state.cache.entries[cache_index]
        new_value = values[local_index]
        if not np.array_equal(entry.irradiance, new_value):
            entry.irradiance = new_value.copy()
            changed.add(entry.entry_id)
    return changed


def _view_changed(
    first: ViewRender,
    second: ViewRender,
    epsilon: float = 1e-12,
) -> bool:
    return bool(
        np.any(np.abs(first.final_display - second.final_display) > epsilon)
        or np.any(np.abs(first.direct_linear - second.direct_linear) > epsilon)
        or np.any(np.abs(first.indirect_linear - second.indirect_linear) > epsilon)
    )


def _changed_views(
    baseline: dict[str, ViewRender],
    other: dict[str, ViewRender],
    epsilon: float = 1e-12,
) -> list[str]:
    return [
        view_id
        for view_id in baseline
        if view_id in other and _view_changed(baseline[view_id], other[view_id], epsilon)
    ]


def _difference_regions(
    baseline: dict[str, ViewRender],
    full: dict[str, ViewRender],
    threshold: float = 1.0 / 255.0,
) -> tuple[list[dict], dict]:
    regions: list[dict] = []
    view_bboxes: dict[str, list[int] | None] = {}
    truncated = False
    for view_id, first in baseline.items():
        second = full[view_id]
        difference = np.max(
            np.abs(first.final_display - second.final_display),
            axis=2,
        )
        mask = difference > threshold
        if not np.any(mask):
            view_bboxes[view_id] = None
            continue
        ys, xs = np.nonzero(mask)
        view_bboxes[view_id] = [
            int(xs.min()),
            int(ys.min()),
            int(xs.max() - xs.min() + 1),
            int(ys.max() - ys.min() + 1),
        ]
        for y in range(mask.shape[0]):
            row = mask[y]
            if not np.any(row):
                continue
            padded = np.concatenate(([False], row, [False]))
            starts = np.nonzero(~padded[:-1] & padded[1:])[0]
            ends = np.nonzero(padded[:-1] & ~padded[1:])[0] - 1
            for start, end in zip(starts, ends):
                if len(regions) >= 200:
                    truncated = True
                    break
                regions.append(
                    {
                        "view_id": view_id,
                        "y": int(y),
                        "x_start": int(start),
                        "x_end": int(end),
                        "max_abs_difference": float(
                            difference[y, start : end + 1].max()
                        ),
                    }
                )
            if truncated:
                break
        if truncated:
            break
    return regions, {"view_bboxes": view_bboxes, "truncated": truncated}


def _candidate_probe_indices(
    scene: Scene,
    probes: ProbeGrid,
    edit: AppliedEdit,
) -> list[int]:
    if edit.affected_light_id is not None:
        return list(range(int(np.prod(probes.dims))))
    boxes = _material_boxes(scene, edit.affected_material_id or "")
    if not boxes:
        return []
    threshold = scene.indirect_max_distance + scene.probe_spacing
    candidates = []
    for flat, point in enumerate(probes.flat_positions):
        if _distance_to_boxes(point, boxes) <= threshold:
            candidates.append(flat)
    return candidates


def _candidate_views(
    state: RenderState,
    edit: AppliedEdit,
    changed_probe_ids: set[int],
) -> list[str]:
    if edit.affected_light_id is not None:
        return [camera.id for camera in state.scene.cameras]
    boxes = _material_boxes(state.scene, edit.affected_material_id or "")
    threshold = state.scene.indirect_max_distance + state.scene.cache_radius
    candidates: set[str] = set()
    for camera in state.scene.cameras:
        gbuffer = state.gbuffers[camera.id]
        if _view_material_visible(
            state.scene,
            gbuffer,
            edit.affected_material_id or "",
        ):
            candidates.add(camera.id)
        if any(
            entry.view_id == camera.id
            and _distance_to_boxes(entry.position, boxes) <= threshold
            for entry in state.cache.entries
        ):
            candidates.add(camera.id)
        if state.views[camera.id].fallback_probe_ids & changed_probe_ids:
            candidates.add(camera.id)
    return [camera.id for camera in state.scene.cameras if camera.id in candidates]


def incremental_edit(
    scene: Scene,
    edit_payload: dict,
) -> tuple[RenderState, RenderState, RenderState, AppliedEdit, dict]:
    edit = apply_edit(scene, edit_payload)
    edited_geometry = Geometry(edit.scene)
    baseline = build_render_state(scene)
    original_entry_fingerprints = {
        entry.entry_id: entry.fingerprint() for entry in baseline.cache.entries
    }
    original_probe_values = baseline.probes.irradiance.copy()

    candidate_probe_ids = _candidate_probe_indices(scene, baseline.probes, edit)
    changed_probe_ids = _recompute_probes(
        baseline,
        edit.scene,
        edited_geometry,
        candidate_probe_ids,
    )
    candidate_views = _candidate_views(baseline, edit, changed_probe_ids)

    candidate_entry_indices = [
        index
        for index, entry in enumerate(baseline.cache.entries)
        if entry.view_id in candidate_views
    ]
    changed_entry_ids = _recompute_cache(
        baseline,
        edit.scene,
        edited_geometry,
        candidate_entry_indices,
    )
    candidate_views_set = set(candidate_views)

    local_views: dict[str, ViewRender] = {}
    for camera in scene.cameras:
        old = baseline.views[camera.id]
        if camera.id not in candidate_views_set:
            local_views[camera.id] = old
            continue
        direct = direct_lighting_for_gbuffer(
            edit.scene,
            edited_geometry,
            baseline.gbuffers[camera.id],
            camera,
        )
        local_views[camera.id] = compose_view(
            edit.scene,
            camera,
            edited_geometry,
            baseline.gbuffers[camera.id],
            baseline.cache,
            baseline.probes,
            direct_linear=direct,
        )
    baseline_local_state = RenderState(
        scene=scene,
        geometry=edited_geometry,
        gbuffers=baseline.gbuffers,
        cache=baseline.cache,
        probes=baseline.probes,
        views=local_views,
        mesh_ids=baseline.mesh_ids,
    )

    full_edited = build_render_state(edit.scene)
    full_changed_entry_ids = {
        entry.entry_id
        for entry in full_edited.cache.entries
        if original_entry_fingerprints.get(entry.entry_id) != entry.fingerprint()
    }
    full_changed_probe_ids = {
        int(flat)
        for flat, value in enumerate(full_edited.probes.irradiance.reshape(-1, 3))
        if full_edited.probes.valid.reshape(-1)[flat]
        and not np.array_equal(original_probe_values.reshape(-1, 3)[flat], value)
    }
    local_changed_views = set(_changed_views(baseline.views, local_views))
    full_changed_views = set(_changed_views(baseline.views, full_edited.views))
    actual_changed_entries = sorted(changed_entry_ids)
    invalidation_match = (
        set(actual_changed_entries) == set(full_changed_entry_ids)
        and changed_probe_ids == full_changed_probe_ids
    )
    missing_views = sorted(full_changed_views - local_changed_views)
    extra_views = sorted(local_changed_views - full_changed_views)
    regions, region_meta = _difference_regions(
        baseline.views,
        full_edited.views,
    )
    local_vs_full_regions, local_vs_full_meta = _difference_regions(
        local_views,
        full_edited.views,
    )
    local_vs_full_max = max(
        (
            float(
                np.max(
                    np.abs(
                        local_views[view_id].final_display
                        - full_edited.views[view_id].final_display
                    )
                )
            )
            for view_id in local_views
        ),
        default=0.0,
    )
    report = {
        "edit": {
            "kind": edit.kind,
            "target_id": edit.target_id,
            "payload": edit.payload,
        },
        "candidate_probe_count": len(candidate_probe_ids),
        "candidate_entry_count": len(candidate_entry_indices),
        "candidate_views": candidate_views,
        "recomputed_views": candidate_views,
        "affected_views": sorted(local_changed_views),
        "baseline_vs_full_changed_views": sorted(full_changed_views),
        "missing_views": missing_views,
        "extra_views": extra_views,
        "affected_view_match": not missing_views and not extra_views,
        "invalidated_entry_ids": actual_changed_entries,
        "actual_changed_entry_ids": actual_changed_entries,
        "invalidated_probe_indices": sorted(changed_probe_ids),
        "actual_changed_probe_indices": sorted(changed_probe_ids),
        "full_changed_entry_ids": sorted(full_changed_entry_ids),
        "full_changed_probe_indices": sorted(full_changed_probe_ids),
        "invalidation_match": invalidation_match,
        "reused_entry_count": len(baseline.cache.entries) - len(actual_changed_entries),
        "local_vs_full": {
            "matches_exactly": local_vs_full_max <= 1e-12,
            "max_abs_pixel_difference": local_vs_full_max,
            "over_1_over_255_regions": local_vs_full_regions,
            "region_summary": local_vs_full_meta,
        },
        "baseline_vs_full": {
            "over_1_over_255_regions": regions,
            "region_summary": region_meta,
        },
    }
    return baseline_local_state, full_edited, baseline, edit, report


def load_edit_file(path: str | Path) -> dict:
    return load_edit(path)
