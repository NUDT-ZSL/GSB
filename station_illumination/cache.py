from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .lighting import SurfaceComputation
from .physics import evaluate_light_point, evaluate_point
from .util import EPS, percentile_summary, round_float, round_vec, vec3


@dataclass
class CacheEntry:
    id: str
    key: str
    cell_index: tuple[int, int, int]
    center: np.ndarray
    normal: np.ndarray
    light_ids: list[str]
    contributing_light_ids: list[str]
    occluder_ids: list[str]
    direct_lux: float
    unoccluded_lux: float
    visibility_weight: float
    indirect_lux: float
    blocked_sample_count: int
    sample_count: int
    queryable: bool = True
    light_contributions_lux: dict[str, float] = field(default_factory=dict)

    def signature(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "key": self.key,
            "cell_index": list(self.cell_index),
            "center": round_vec(self.center),
            "normal": round_vec(self.normal),
            "light_ids": list(self.light_ids),
            "contributing_light_ids": list(self.contributing_light_ids),
            "occluder_ids": list(self.occluder_ids),
            "dependency_signature": "|".join(self.light_ids) + "::" + "|".join(self.occluder_ids),
            "direct_lux": round_float(self.direct_lux),
            "unoccluded_lux": round_float(self.unoccluded_lux),
            "visibility_weight": round_float(self.visibility_weight),
            "indirect_lux": round_float(self.indirect_lux),
            "blocked_sample_count": int(self.blocked_sample_count),
            "sample_count": int(self.sample_count),
            "queryable": self.queryable,
            "light_contributions_lux": {
                key: round_float(value)
                for key, value in sorted(self.light_contributions_lux.items())
            },
        }


@dataclass
class IrradianceCache:
    project: dict[str, Any]
    entries: dict[str, CacheEntry]
    cell_size: tuple[float, float, float]
    origin: tuple[float, float, float]
    cell_counts: tuple[int, int, int]
    candidate_cell_count: int
    sample_count: int
    indirect_factor: float

    @property
    def key_format(self) -> str:
        return "cx|cy|cz"

    def key_for_point(self, point: np.ndarray) -> str:
        index = self.cell_index_for_point(point)
        return self.key_for_index(index)

    def key_for_index(self, index: tuple[int, int, int]) -> str:
        return f"{index[0]}|{index[1]}|{index[2]}"

    def cell_index_for_point(self, point: np.ndarray) -> tuple[int, int, int]:
        return (
            int(np.clip(math.floor((float(point[0]) - self.origin[0]) / self.cell_size[0]), 0, self.cell_counts[0] - 1)),
            int(np.clip(math.floor((float(point[1]) - self.origin[1]) / self.cell_size[1]), 0, self.cell_counts[1] - 1)),
            int(np.clip(math.floor((float(point[2]) - self.origin[2]) / self.cell_size[2]), 0, self.cell_counts[2] - 1)),
        )

    def distance_to_cell_boundary(self, point: np.ndarray) -> float:
        index = self.cell_index_for_point(point)
        local_x = (float(point[0]) - self.origin[0]) / self.cell_size[0] - index[0]
        local_y = (float(point[1]) - self.origin[1]) / self.cell_size[1] - index[1]
        distances = [
            local_x * self.cell_size[0],
            (1.0 - local_x) * self.cell_size[0],
            local_y * self.cell_size[1],
            (1.0 - local_y) * self.cell_size[1],
        ]
        return float(min(distances))

    def to_json(self, queries: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": "station-irradiance-cache/v1",
            "key_format": self.key_format,
            "cell_size_m": [round_float(value) for value in self.cell_size],
            "origin": [round_float(value) for value in self.origin],
            "cell_counts": list(self.cell_counts),
            "candidate_cell_count": int(self.candidate_cell_count),
            "entry_count": len(self.entries),
            "sparse_probe_ratio": round_float(len(self.entries) / max(self.candidate_cell_count, 1)),
            "sample_count_per_light": int(self.sample_count),
            "indirect_factor": round_float(self.indirect_factor),
            "config": self.project["analysis_config"]["cache"],
            "entries": [self.entries[key].signature() for key in sorted(self.entries)],
        }
        if queries is not None:
            payload["queries"] = queries
        return payload


@dataclass
class QueryResult:
    viewpoint_id: str
    approximate: np.ndarray
    exact: np.ndarray
    hit_mask: np.ndarray
    fallback_mask: np.ndarray
    used_probe_ids: list[str]
    hit_count: int
    miss_count: int
    fallback_count: int
    no_probe_fallback_count: int
    hit_rate: float
    error_summary: dict[str, Any]
    error_histogram: dict[str, int]
    absolute_error: np.ndarray = field(repr=False)


def _light_bounds(light: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    corners = []
    center = vec3(light.get("dependency_anchor", light["center"]))
    axis_u = vec3(light["axis_u"])
    axis_v = vec3(light["axis_v"])
    half_u = float(light["size_u_m"]) * 0.5
    half_v = float(light["size_v_m"]) * 0.5
    for sign_u, sign_v in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        corners.append(center + sign_u * half_u * axis_u + sign_v * half_v * axis_v)
    array = np.asarray(corners, dtype=np.float64)
    return np.min(array, axis=0), np.max(array, axis=0)


def _distance_to_light(light: dict[str, Any], point: np.ndarray) -> float:
    minimum, maximum = _light_bounds(light)
    closest_xy = np.clip(point[:2], minimum[:2], maximum[:2])
    return float(np.linalg.norm(point[:2] - closest_xy))


def _dependency_light_ids(project: dict[str, Any], point: np.ndarray) -> list[str]:
    config = project["analysis_config"]["cache"]
    radius = float(config["light_dependency_radius_m"]) + float(config["dependency_movement_margin_m"])
    return sorted(
        str(light["id"])
        for light in project["lights"]
        if _distance_to_light(light, point) <= radius
    )


def _indirect_factor(project: dict[str, Any]) -> float:
    model = project["analysis_config"]["cache"]["indirect_model"]
    return float(model["floor_albedo"]) * float(model["canopy_view_factor_fraction"])


def _compute_entry(
    project: dict[str, Any],
    cache_id: str,
    cell_index: tuple[int, int, int],
    key: str,
    center: np.ndarray,
    normal: np.ndarray,
    light_ids: list[str],
    sample_count: int,
    indirect_factor: float,
) -> CacheEntry:
    config = project["analysis_config"]["cache"]
    result = evaluate_point(project, center, normal, sample_count=sample_count)
    selected = [item for item in result["per_light"] if str(item["light_id"]) in set(light_ids)]
    direct = float(sum(float(item["visible_lux"]) for item in selected))
    unoccluded = float(sum(float(item["unoccluded_lux"]) for item in selected))
    visibility = direct / unoccluded if unoccluded > EPS else 0.0
    contributing = sorted(
        str(item["light_id"])
        for item in selected
        if float(item["visible_lux"]) >= float(config["dependency_min_light_lux"])
    )
    occluders = sorted(
        {
            str(occluder_id)
            for item in selected
            for occluder_id in item["occluder_ids"]
        }
    )
    blocked_count = int(sum(int(item["blocked_sample_count"]) for item in selected))
    selected_sample_count = int(sum(int(item["sample_count"]) for item in selected))
    indirect = direct * indirect_factor
    contributions = {
        str(item["light_id"]): float(item["visible_lux"]) for item in selected
    }
    return CacheEntry(
        id=cache_id,
        key=key,
        cell_index=cell_index,
        center=center.copy(),
        normal=normal.copy(),
        light_ids=list(light_ids),
        contributing_light_ids=contributing,
        occluder_ids=occluders,
        direct_lux=direct,
        unoccluded_lux=unoccluded,
        visibility_weight=visibility,
        indirect_lux=indirect,
        blocked_sample_count=blocked_count,
        sample_count=selected_sample_count,
        light_contributions_lux=contributions,
    )


def build_cache(
    project: dict[str, Any],
    floor: SurfaceComputation,
    sample_count: int | None = None,
) -> IrradianceCache:
    config = project["analysis_config"]["cache"]
    cell_size = tuple(float(value) for value in config["cell_size_m"])
    origin = (
        float(floor.mesh["origin"][0]),
        float(floor.mesh["origin"][1]),
        0.0,
    )
    length_x = float(floor.mesh["length_x_m"])
    width_y = float(floor.mesh["width_y_m"])
    cell_counts = (
        max(1, int(math.ceil(length_x / cell_size[0]))),
        max(1, int(math.ceil(width_y / cell_size[1]))),
        1,
    )
    count = int(sample_count or config["entry_sample_count"])
    factor = _indirect_factor(project)
    entries: dict[str, CacheEntry] = {}
    candidate_count = 0
    for cz in range(cell_counts[2]):
        for cy in range(cell_counts[1]):
            for cx in range(cell_counts[0]):
                candidate_count += 1
                if (cx + 2 * cy + 3 * cz) % int(config["probe_modulus"]) == int(config["probe_excluded_residue"]):
                    continue
                center = np.asarray(
                    [
                        origin[0] + (cx + 0.5) * cell_size[0],
                        origin[1] + (cy + 0.5) * cell_size[1],
                        origin[2] + (cz + 0.5) * cell_size[2],
                    ],
                    dtype=np.float64,
                )
                center[0] = min(center[0], origin[0] + length_x - 1.0e-9)
                center[1] = min(center[1], origin[1] + width_y - 1.0e-9)
                key = f"{cx}|{cy}|{cz}"
                cache_id = f"P{len(entries):04d}"
                light_ids = _dependency_light_ids(project, center)
                entries[key] = _compute_entry(
                    project,
                    cache_id,
                    (cx, cy, cz),
                    key,
                    center,
                    np.asarray(floor.mesh["normal"], dtype=np.float64),
                    light_ids,
                    count,
                    factor,
                )
    return IrradianceCache(
        project=project,
        entries=entries,
        cell_size=cell_size,
        origin=origin,
        cell_counts=cell_counts,
        candidate_cell_count=candidate_count,
        sample_count=count,
        indirect_factor=factor,
    )


def update_cache(
    cache: IrradianceCache,
    updated_project: dict[str, Any],
    target_light_id: str,
    sample_count: int | None = None,
) -> tuple[IrradianceCache, list[str], list[str]]:
    invalidated = sorted(
        key
        for key, entry in cache.entries.items()
        if target_light_id in entry.light_ids
    )
    epsilon = float(
        updated_project["analysis_config"]["consistency"]["update_changed_epsilon_lux"]
    )
    effective_invalidated: list[str] = []
    for key in invalidated:
        entry = cache.entries[key]
        old_contribution = float(entry.light_contributions_lux.get(target_light_id, 0.0))
        if old_contribution > epsilon:
            effective_invalidated.append(key)
            continue
        probe = evaluate_light_point(
            updated_project,
            entry.center,
            entry.normal,
            target_light_id,
            sample_count=cache.sample_count,
        )
        if float(probe["visible_lux"]) > epsilon:
            effective_invalidated.append(key)
    invalidated = effective_invalidated
    count = int(sample_count or cache.sample_count)
    entries = {
        key: CacheEntry(**entry.__dict__)
        for key, entry in cache.entries.items()
        if key not in set(invalidated)
    }
    for key in invalidated:
        old = cache.entries[key]
        entries[key] = _compute_entry(
            updated_project,
            old.id,
            old.cell_index,
            old.key,
            old.center,
            old.normal,
            old.light_ids,
            count,
            cache.indirect_factor,
        )
    updated = IrradianceCache(
        project=updated_project,
        entries=entries,
        cell_size=cache.cell_size,
        origin=cache.origin,
        cell_counts=cache.cell_counts,
        candidate_cell_count=cache.candidate_cell_count,
        sample_count=count,
        indirect_factor=cache.indirect_factor,
    )
    changed = sorted(
        key
        for key in cache.entries
        if key in updated.entries
        and (
            abs(cache.entries[key].direct_lux - updated.entries[key].direct_lux) > epsilon
            or abs(cache.entries[key].indirect_lux - updated.entries[key].indirect_lux) > epsilon
        )
    )
    return updated, invalidated, changed


def query_cache(cache: IrradianceCache, point: np.ndarray) -> tuple[float, bool, list[str], bool]:
    config = cache.project["analysis_config"]["cache"]
    key = cache.key_for_point(point)
    entry = cache.entries.get(key)
    if entry is not None:
        return entry.indirect_lux, True, [entry.id], False
    radius = float(config["fallback_radius_m"])
    neighbor_count = int(config["fallback_neighbor_count"])
    candidates = [
        candidate
        for candidate in cache.entries.values()
        if float(np.linalg.norm(candidate.center - vec3(point))) <= radius
    ]
    if not candidates:
        candidates = sorted(
            cache.entries.values(),
            key=lambda candidate: float(np.linalg.norm(candidate.center - vec3(point))),
        )[:neighbor_count]
    else:
        candidates.sort(
            key=lambda candidate: (
                float(np.linalg.norm(candidate.center - vec3(point))),
                candidate.key,
            )
        )
        candidates = candidates[:neighbor_count]
    if not candidates:
        return 0.0, False, [], True
    weighted_sum = 0.0
    weight_sum = 0.0
    used: list[str] = []
    for candidate in candidates:
        distance = float(np.linalg.norm(candidate.center - vec3(point)))
        weight = 1.0 / (distance * distance + 0.0025)
        normal_alignment = max(0.0, float(np.dot(candidate.normal, np.asarray([0.0, 0.0, 1.0]))))
        weight *= 0.25 + 0.75 * normal_alignment
        weighted_sum += candidate.indirect_lux * weight
        weight_sum += weight
        used.append(candidate.id)
    return weighted_sum / weight_sum, False, used, False


def _error_histogram(values: np.ndarray, bins: list[float]) -> dict[str, int]:
    cleaned = np.asarray(values, dtype=np.float64)
    cleaned = cleaned[np.isfinite(cleaned)]
    histogram: dict[str, int] = {}
    for lower, upper in zip(bins, bins[1:]):
        count = int(np.count_nonzero((cleaned >= lower) & (cleaned < upper)))
        histogram[f"[{lower},{upper})"] = count
    last = bins[-1] if bins else 0.0
    histogram[f"[{last},inf)"] = int(np.count_nonzero(cleaned >= last))
    return histogram


def query_frame(
    cache: IrradianceCache,
    floor: SurfaceComputation,
    frame: Any,
) -> QueryResult:
    config = cache.project["analysis_config"]["cache"]
    width = frame.direct_lux.shape[1]
    height = frame.direct_lux.shape[0]
    approximate = np.zeros((height, width), dtype=np.float64)
    exact = np.zeros_like(approximate)
    hit_mask = np.zeros((height, width), dtype=bool)
    fallback_mask = np.zeros((height, width), dtype=bool)
    used_probe_ids: list[list[str]] = []
    no_probe_fallback = 0
    for row in range(height):
        row_used: list[str] = []
        for col in range(width):
            if not bool(frame.valid_floor[row, col]):
                continue
            point = np.asarray([frame.world_x[row, col], frame.world_y[row, col], 0.0], dtype=np.float64)
            value, hit, used, no_probe = query_cache(cache, point)
            approximate[row, col] = value
            exact[row, col] = float(floor.sample_grid(floor.direct_grid, point)) * cache.indirect_factor
            hit_mask[row, col] = hit
            fallback_mask[row, col] = not hit
            if not hit:
                no_probe_fallback += int(no_probe)
            used_probe_ids.extend(used)
            row_used.extend(used)
    valid = frame.valid_floor
    errors = np.where(valid, np.abs(approximate - exact), np.nan)
    hit_count = int(np.count_nonzero(hit_mask & valid))
    fallback_count = int(np.count_nonzero(fallback_mask & valid))
    total = hit_count + fallback_count
    clean_errors = errors[np.isfinite(errors)]
    histogram = _error_histogram(clean_errors, [float(value) for value in config["error_histogram_bins_lux"]])
    relative = np.where(
        valid,
        np.abs(approximate - exact) / np.maximum(np.abs(exact), 1.0e-12),
        np.nan,
    )
    relative_clean = relative[np.isfinite(relative)]
    error_summary = {
        "absolute_lux": percentile_summary(clean_errors),
        "relative": percentile_summary(relative_clean),
        "histogram_bins_lux": config["error_histogram_bins_lux"],
        "histogram_counts": histogram,
    }
    return QueryResult(
        viewpoint_id=str(frame.viewpoint["id"]),
        approximate=approximate,
        exact=exact,
        hit_mask=hit_mask,
        fallback_mask=fallback_mask,
        used_probe_ids=used_probe_ids,
        hit_count=hit_count,
        miss_count=fallback_count,
        fallback_count=fallback_count,
        no_probe_fallback_count=no_probe_fallback,
        hit_rate=hit_count / max(total, 1),
        error_summary=error_summary,
        error_histogram=histogram,
        absolute_error=errors,
    )


def query_all_views(
    cache: IrradianceCache,
    floor: SurfaceComputation,
    frames: list[Any],
) -> list[QueryResult]:
    return [query_frame(cache, floor, frame) for frame in frames]


def query_result_to_json(result: QueryResult, frame: Any) -> dict[str, Any]:
    def value_or_none(value: float) -> float | None:
        return round_float(value) if np.isfinite(value) else None

    approximate = np.where(frame.valid_floor, result.approximate, np.nan)
    exact = np.where(frame.valid_floor, result.exact, np.nan)
    return {
        "viewpoint_id": result.viewpoint_id,
        "hit_count": result.hit_count,
        "miss_count": result.miss_count,
        "fallback_count": result.fallback_count,
        "no_probe_fallback_count": result.no_probe_fallback_count,
        "hit_rate": round_float(result.hit_rate),
        "used_probe_count": len(set(result.used_probe_ids)),
        "fallback_method": "inverse_square_distance_weighted_neighbor_probe_reconstruction",
        "approximate_indirect_lux": [
            [value_or_none(item) for item in row]
            for row in approximate
        ],
        "exact_indirect_lux": [
            [value_or_none(item) for item in row]
            for row in exact
        ],
        "error_distribution": result.error_summary,
    }


def aggregate_query_json(results: list[QueryResult], frames: list[Any]) -> dict[str, Any]:
    per_view = [query_result_to_json(result, frame) for result, frame in zip(results, frames)]
    total_hits = sum(result.hit_count for result in results)
    total_misses = sum(result.miss_count for result in results)
    all_errors = np.concatenate(
        [result.absolute_error[np.isfinite(result.absolute_error)] for result in results]
    )
    aggregate = {
        "hit_count": total_hits,
        "miss_count": total_misses,
        "fallback_count": total_misses,
        "no_probe_fallback_count": sum(result.no_probe_fallback_count for result in results),
        "hit_rate": round_float(total_hits / max(total_hits + total_misses, 1)),
        "error_distribution": {
            "absolute_lux": percentile_summary(all_errors),
            "histogram_bins_lux": results[0].error_summary["histogram_bins_lux"] if results else [],
            "histogram_counts": _error_histogram(
                all_errors,
                results[0].error_summary["histogram_bins_lux"] if results else [0.0],
            ),
        },
    }
    return {
        "schema": "station-irradiance-cache-queries/v1",
        "aggregate": aggregate,
        "per_viewpoint": per_view,
    }
