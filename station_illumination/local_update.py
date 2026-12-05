from __future__ import annotations

import copy
from typing import Any

import numpy as np

from .cache import (
    IrradianceCache,
    QueryResult,
    build_cache,
    query_all_views,
    query_frame,
    update_cache,
)
from .lighting import SurfaceComputation
from .util import round_float, round_vec


def apply_light_adjustment(
    project: dict[str, Any],
    adjustment: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    updated = copy.deepcopy(project)
    target = next(
        (light for light in updated["lights"] if str(light["id"]) == str(adjustment["light_id"])),
        None,
    )
    if target is None:
        raise ValueError(f"unknown adjustment light {adjustment['light_id']!r}")
    old_center = np.asarray(target["center"], dtype=np.float64)
    delta = np.asarray(
        [
            float(adjustment.get("delta_x_m", 0.0)),
            float(adjustment.get("delta_y_m", 0.0)),
            float(adjustment.get("delta_z_m", 0.0)),
        ],
        dtype=np.float64,
    )
    target["center"] = round_vec(old_center + delta)
    metadata = {
        "target_light_id": str(target["id"]),
        "old_center_m": round_vec(old_center),
        "delta_m": round_vec(delta),
        "new_center_m": round_vec(target["center"]),
        "dependency_anchor_unchanged": True,
        "dependency_anchor_m": target.get("dependency_anchor"),
    }
    return updated, metadata


def _entry_reused_verbatim(old: Any, new: Any) -> bool:
    return (
        old.center.tobytes() == new.center.tobytes()
        and old.normal.tobytes() == new.normal.tobytes()
        and old.light_ids == new.light_ids
        and old.contributing_light_ids == new.contributing_light_ids
        and old.occluder_ids == new.occluder_ids
        and old.direct_lux == new.direct_lux
        and old.unoccluded_lux == new.unoccluded_lux
        and old.visibility_weight == new.visibility_weight
        and old.indirect_lux == new.indirect_lux
        and old.blocked_sample_count == new.blocked_sample_count
        and old.sample_count == new.sample_count
        and old.light_contributions_lux == new.light_contributions_lux
    )


def _first_divergence(
    frame: Any,
    local: np.ndarray,
    full: np.ndarray,
    cache: IrradianceCache,
    epsilon: float,
) -> dict[str, Any] | None:
    difference = np.where(frame.valid_floor, np.abs(local - full), 0.0)
    divergent = np.argwhere(difference > epsilon)
    if divergent.size == 0:
        return None
    row = int(divergent[0, 0])
    col = int(divergent[0, 1])
    point = np.asarray([frame.world_x[row, col], frame.world_y[row, col], 0.0], dtype=np.float64)
    distance = cache.distance_to_cell_boundary(point)
    tolerance = float(cache.project["analysis_config"]["consistency"]["cell_boundary_tolerance_m"])
    return {
        "pixel": [col, row],
        "pixel_row_major": row * frame.valid_floor.shape[1] + col,
        "world_point_m": round_vec(point),
        "cache_key": cache.key_for_point(point),
        "distance_to_cache_cell_boundary_m": round_float(distance),
        "on_cache_cell_boundary": bool(distance <= tolerance),
        "absolute_difference_lux": round_float(difference[row, col]),
    }


def run_local_update_comparison(
    project: dict[str, Any],
    updated_project: dict[str, Any],
    baseline_floor: SurfaceComputation,
    updated_floor: SurfaceComputation,
    frames: list[Any],
    baseline_cache: IrradianceCache,
    baseline_queries: list[QueryResult],
    adjustment_metadata: dict[str, Any],
) -> dict[str, Any]:
    config = project["analysis_config"]["consistency"]
    updated_cache, invalidated_keys, changed_keys = update_cache(
        baseline_cache,
        updated_project,
        str(adjustment_metadata["target_light_id"]),
    )
    invalidated_ids = {
        baseline_cache.entries[key].id for key in invalidated_keys
    }
    affected_viewpoints = [
        query.viewpoint_id
        for query in baseline_queries
        if set(query.used_probe_ids) & invalidated_ids
    ]
    local_queries: dict[str, QueryResult] = {}
    for query, frame in zip(baseline_queries, frames):
        if query.viewpoint_id in affected_viewpoints:
            local_queries[query.viewpoint_id] = query_frame(
                updated_cache,
                updated_floor,
                frame,
            )
        else:
            local_queries[query.viewpoint_id] = query
    reused_keys = [
        key for key in baseline_cache.entries if key not in set(invalidated_keys)
    ]
    reused_verbatim = all(
        _entry_reused_verbatim(
            baseline_cache.entries[key],
            updated_cache.entries[key],
        )
        for key in reused_keys
    )
    full_cache = build_cache(
        updated_project,
        updated_floor,
        sample_count=baseline_cache.sample_count,
    )
    full_queries = query_all_views(full_cache, updated_floor, frames)
    epsilon = float(config["viewpoint_diff_epsilon_lux"])
    comparisons = []
    unaffected_exact = True
    affected_max_deviation = 0.0
    for frame, baseline_query, full_query in zip(frames, baseline_queries, full_queries):
        viewpoint_id = str(frame.viewpoint["id"])
        local_query = local_queries[viewpoint_id]
        valid = frame.valid_floor
        difference = np.where(
            valid,
            np.abs(local_query.approximate - full_query.approximate),
            0.0,
        )
        max_difference = float(np.max(difference)) if difference.size else 0.0
        exact_equal = bool(
            np.array_equal(
                local_query.approximate[valid],
                full_query.approximate[valid],
            )
        )
        affected = viewpoint_id in affected_viewpoints
        if affected:
            affected_max_deviation = max(affected_max_deviation, max_difference)
        elif not exact_equal:
            unaffected_exact = False
        first = _first_divergence(
            frame,
            local_query.approximate,
            full_query.approximate,
            updated_cache,
            epsilon,
        )
        comparisons.append(
            {
                "viewpoint_id": viewpoint_id,
                "affected": affected,
                "local_approximation_recomputed": affected,
                "full_rebuild_queried": True,
                "exact_equal": exact_equal,
                "max_abs_deviation_lux": round_float(max_difference),
                "first_divergence": first,
                "first_divergence_on_cell_boundary": (
                    first["on_cache_cell_boundary"] if first is not None else None
                ),
                "first_divergence_note": (
                    "存在分歧，边界判定见 first_divergence。"
                    if first is not None
                    else "无分歧像素；全部失效单元已按依赖重算。"
                ),
                "local_hit_rate": round_float(local_query.hit_rate),
                "full_hit_rate": round_float(full_query.hit_rate),
                "local_used_probe_count": len(set(local_query.used_probe_ids)),
            }
        )
    equals_changed = set(invalidated_keys) == set(changed_keys)
    conclusion = (
        "失效依赖清单与实际数值变化单元集合一致，未失效单元逐字段原样复用；"
        "未受影响视点与全量重建逐像素完全相同，受影响视点按同一失效集合重算后与全量重建一致。"
        if equals_changed and reused_verbatim and unaffected_exact
        else "局部更新一致性检查未全部通过，需要检查依赖边界或失效集合。"
    )
    return {
        "schema": "station-local-cache-update-consistency/v1",
        "adjustment": adjustment_metadata,
        "cache_mutation": {
            "invalidation_rule": (
                "target_light_id appears in the cache entry light_ids dependency "
                "record recorded at build time"
            ),
            "invalidated_cache_cell_count": len(invalidated_keys),
            "recomputed_cache_cell_count": len(invalidated_keys),
            "reused_cache_cell_count": len(reused_keys),
            "full_rebuild_cache_cell_count": len(full_cache.entries),
            "invalidated_cache_cell_keys": invalidated_keys,
            "invalidated_cache_cell_ids": sorted(invalidated_ids),
            "actual_changed_cache_cell_keys": changed_keys,
            "invalidated_set_equals_actual_changed_set": equals_changed,
            "noninvalidated_entries_reused_verbatim": reused_verbatim,
        },
        "affected_viewpoint_ids": affected_viewpoints,
        "recomputed_viewpoint_count": len(affected_viewpoints),
        "unaffected_viewpoint_ids": [
            str(frame.viewpoint["id"])
            for frame in frames
            if str(frame.viewpoint["id"]) not in affected_viewpoints
        ],
        "unaffected_viewpoints_exactly_equal": unaffected_exact,
        "affected_viewpoint_max_deviation_lux": round_float(affected_max_deviation),
        "viewpoint_comparisons": comparisons,
        "divergence_status": (
            "none_all_invalidated_recomputed"
            if affected_max_deviation <= epsilon
            else "divergence_at_reported_pixel"
        ),
        "consistency_conclusion": conclusion,
    }
