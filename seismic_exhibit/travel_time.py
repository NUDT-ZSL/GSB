from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np

from .models import Project, Site, Source

_EPS = 1e-12


@dataclass(frozen=True)
class DepthSegment:
    layer_index: int
    layer_id: str
    top: float
    bottom: float
    thickness: float
    vs: float


@dataclass
class TravelField:
    x_values: np.ndarray
    z_values: np.ndarray
    z_samples: np.ndarray
    distances: np.ndarray
    sample_times: np.ndarray
    grid_times: np.ndarray
    source_x: float
    source_depth: float
    algorithm: str = "direct_snell_plus_critical_head_wave"

    def times_for_distance(self, distance: float) -> np.ndarray:
        distance = float(distance)
        if distance <= 0.0:
            return self.sample_times[:, 0].copy()
        upper = float(self.distances[-1])
        if distance > upper + _EPS:
            raise ValueError("distance exceeds travel field extent")
        return np.array(
            [
                float(np.interp(distance, self.distances, row))
                for row in self.sample_times
            ]
        )


def _depth_segments(site: Site, depth_a: float, depth_b: float) -> list[DepthSegment]:
    if abs(depth_a - depth_b) <= _EPS:
        return []
    low = min(depth_a, depth_b)
    high = max(depth_a, depth_b)
    result: list[DepthSegment] = []
    for index, layer in enumerate(site.layers):
        top = max(low, layer.top_depth)
        bottom = min(high, layer.bottom_depth)
        if bottom - top > _EPS:
            result.append(
                DepthSegment(
                    layer_index=index,
                    layer_id=layer.id,
                    top=top,
                    bottom=bottom,
                    thickness=bottom - top,
                    vs=layer.vs,
                )
            )
    if not result:
        layer = site.layer_at_depth(0.5 * (low + high))
        result.append(
            DepthSegment(
                layer_index=site.layers.index(layer),
                layer_id=layer.id,
                top=low,
                bottom=high,
                thickness=high - low,
                vs=layer.vs,
            )
        )
    return result


def _ray_terms(segments: Sequence[DepthSegment], p: np.ndarray | float) -> tuple[Any, Any]:
    p_array = np.asarray(p, dtype=float)
    horizontal = np.zeros_like(p_array, dtype=float)
    vertical_time = np.zeros_like(p_array, dtype=float)
    for segment in segments:
        argument = np.clip(p_array * segment.vs, 0.0, 1.0 - 1e-15)
        root = np.sqrt(np.maximum(1.0 - argument * argument, 1e-30))
        horizontal += segment.thickness * argument / root
        vertical_time += segment.thickness / (segment.vs * root)
    return horizontal, vertical_time


def direct_travel_times(
    site: Site,
    source_depth: float,
    target_depths: Sequence[float] | np.ndarray,
    distances: Sequence[float] | np.ndarray,
) -> np.ndarray:
    """Travel times for the direct Snell ray between two depths."""
    distances_array = np.asarray(distances, dtype=float)
    if distances_array.ndim != 1:
        raise ValueError("distances must be one-dimensional")
    result = np.empty((len(target_depths), distances_array.size), dtype=float)
    for row, target_depth in enumerate(target_depths):
        target = float(target_depth)
        if abs(target - source_depth) <= 1e-10:
            velocity = site.layer_at_depth(target).vs
            result[row] = distances_array / velocity
            continue
        segments = _depth_segments(site, source_depth, target)
        if distances_array.size == 0:
            continue
        max_velocity = max(segment.vs for segment in segments)
        p_high = (1.0 - 1e-12) / max_velocity
        p_low = np.zeros_like(distances_array)
        p_upper = np.full_like(distances_array, p_high)
        for _ in range(64):
            p_mid = 0.5 * (p_low + p_upper)
            horizontal, _ = _ray_terms(segments, p_mid)
            mask = horizontal < distances_array
            p_low = np.where(mask, p_mid, p_low)
            p_upper = np.where(mask, p_upper, p_mid)
        _, times = _ray_terms(segments, 0.5 * (p_low + p_upper))
        max_horizontal, _ = _ray_terms(segments, p_high)
        times = np.where(distances_array <= float(max_horizontal) + 1e-9, times, np.inf)
        result[row] = times
    return result


def _head_wave_times(
    site: Site,
    source_depth: float,
    target_depth: float,
    distances: np.ndarray,
) -> np.ndarray:
    """Earliest critical refractions along interfaces below both endpoints."""
    lower_endpoint = max(source_depth, target_depth)
    best = np.full_like(distances, np.inf, dtype=float)
    for interface_index, interface_depth in enumerate(site.interfaces):
        if interface_depth < lower_endpoint - 1e-9:
            continue
        head_layer = site.layers[interface_index + 1]
        p = 1.0 / head_layer.vs
        source_segments = _depth_segments(site, source_depth, interface_depth)
        target_segments = _depth_segments(site, target_depth, interface_depth)
        if any(p * segment.vs >= 1.0 - 1e-12 for segment in source_segments + target_segments):
            continue
        source_horizontal, source_time = _ray_terms(source_segments, p)
        target_horizontal, target_time = _ray_terms(target_segments, p)
        interface_distance = distances - float(source_horizontal + target_horizontal)
        valid = interface_distance >= -1e-10
        if not np.any(valid):
            continue
        candidate = float(source_time + target_time) + np.maximum(interface_distance, 0.0) / head_layer.vs
        best = np.where(valid & (candidate < best), candidate, best)
    return best


def travel_times_for_depths(
    site: Site,
    source_depth: float,
    target_depths: Sequence[float] | np.ndarray,
    distances: Sequence[float] | np.ndarray,
) -> np.ndarray:
    """First-arrival times including direct, head-wave and interface closure."""
    distances_array = np.asarray(distances, dtype=float)
    targets = np.asarray(target_depths, dtype=float)
    query_depths = np.unique(
        np.concatenate(
            [
                targets,
                np.asarray(site.interfaces, dtype=float),
            ]
        )
    )
    query_depths = np.maximum(query_depths, 0.0)
    direct = direct_travel_times(site, source_depth, query_depths, distances_array)
    raw = direct.copy()
    for row, target_depth in enumerate(query_depths):
        target = float(target_depth)
        if abs(target - source_depth) <= 1e-10:
            head = np.full_like(distances_array, np.inf)
        else:
            head = _head_wave_times(site, source_depth, target, distances_array)
        raw[row] = np.minimum(raw[row], head)

    # A wave that has reached an interface at horizontal distance r can
    # continue vertically to another depth at the same horizontal position.
    # This is a valid ray-path concatenation and closes the first-arrival
    # branch exactly at a layer boundary where a monotonic direct ray has no
    # admissible Snell parameter.
    interface_indices = {
        index
        for index, depth in enumerate(query_depths)
        if any(abs(depth - interface) <= 1e-12 for interface in site.interfaces)
    }
    result = np.empty((targets.size, distances_array.size), dtype=float)
    for row, target_depth in enumerate(targets):
        target = float(target_depth)
        query_row = int(np.argmin(np.abs(query_depths - target)))
        best = raw[query_row].copy()
        for interface_index in interface_indices:
            interface_depth = float(query_depths[interface_index])
            segments = _depth_segments(site, interface_depth, target)
            vertical_time = sum(segment.thickness / segment.vs for segment in segments)
            candidate = raw[interface_index] + vertical_time
            best = np.minimum(best, candidate)
        result[row] = best
    return result


def travel_time_to_point(
    site: Site,
    source: Source,
    target_x: float,
    target_depth: float,
) -> dict[str, Any]:
    distance = abs(float(target_x) - source.x)
    times = travel_times_for_depths(site, source.depth, [target_depth], [distance])[0]
    return {
        "distance": distance,
        "time": float(times[0]),
        "target_x": float(target_x),
        "target_depth": float(target_depth),
    }


def _solve_direct_ray_parameter(
    site: Site,
    source_depth: float,
    target_depth: float,
    distance: float,
) -> float:
    if distance <= 0.0 or abs(source_depth - target_depth) <= 1e-10:
        return 0.0
    segments = _depth_segments(site, source_depth, target_depth)
    max_velocity = max(segment.vs for segment in segments)
    low = 0.0
    high = (1.0 - 1e-12) / max_velocity
    for _ in range(80):
        mid = 0.5 * (low + high)
        horizontal, _ = _ray_terms(segments, mid)
        if float(horizontal) < distance:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


def resolve_ray(
    site: Site,
    source: Source,
    target_x: float,
    target_depth: float,
) -> dict[str, Any]:
    """Resolve the first-arriving ray and return an auditable path."""
    distance = abs(float(target_x) - source.x)
    direct_p = _solve_direct_ray_parameter(site, source.depth, target_depth, distance)
    direct_segments = _depth_segments(site, source.depth, target_depth)
    direct_horizontal, direct_time_value = _ray_terms(direct_segments, direct_p)
    if direct_segments:
        direct_time = float(direct_time_value)
    else:
        direct_time = distance / site.layer_at_depth(target_depth).vs

    best_mode = "direct"
    best_time = direct_time
    best_interface: float | None = None
    best_p = float(direct_p)
    if abs(source.depth - target_depth) > 1e-10:
        for interface_index, interface_depth in enumerate(site.interfaces):
            if interface_depth <= max(source.depth, target_depth) + 1e-10:
                continue
            head_layer = site.layers[interface_index + 1]
            p = 1.0 / head_layer.vs
            source_segments = _depth_segments(site, source.depth, interface_depth)
            target_segments = _depth_segments(site, target_depth, interface_depth)
            if any(p * segment.vs >= 1.0 - 1e-12 for segment in source_segments + target_segments):
                continue
            source_horizontal, source_time = _ray_terms(source_segments, p)
            target_horizontal, target_time = _ray_terms(target_segments, p)
            interface_distance = distance - float(source_horizontal + target_horizontal)
            if interface_distance < -1e-10:
                continue
            candidate = float(source_time + target_time) + max(0.0, interface_distance) / head_layer.vs
            if candidate < best_time - 1e-12:
                best_mode = "critical_head_wave"
                best_time = candidate
                best_interface = float(interface_depth)
                best_p = float(p)

    sign = 1.0 if target_x >= source.x else -1.0
    path: list[dict[str, float]] = [
        {"x": float(source.x), "z": float(source.depth), "t": 0.0}
    ]
    cumulative_time = 0.0
    if best_mode == "direct":
        if abs(source.depth - target_depth) <= 1e-10:
            path.append({"x": float(target_x), "z": float(target_depth), "t": direct_time})
        else:
            depth_cursor = source.depth
            x_cursor = source.x
            direction = 1.0 if target_depth > source.depth else -1.0
            for segment in direct_segments:
                argument = min(best_p * segment.vs, 1.0 - 1e-15)
                root = math.sqrt(max(1.0 - argument * argument, 1e-30))
                segment_time = segment.thickness / (segment.vs * root)
                segment_horizontal = segment.thickness * argument / root
                cumulative_time += segment_time
                depth_cursor += direction * segment.thickness
                x_cursor += sign * segment_horizontal
                path.append(
                    {
                        "x": float(x_cursor),
                        "z": float(depth_cursor),
                        "t": float(cumulative_time),
                    }
                )
            if path:
                path[-1]["x"] = float(target_x)
                path[-1]["z"] = float(target_depth)
                path[-1]["t"] = direct_time
    else:
        assert best_interface is not None
        head_layer_index = next(
            index
            for index, interface in enumerate(site.interfaces)
            if abs(interface - best_interface) <= 1e-10
        )
        head_velocity = site.layers[head_layer_index + 1].vs
        source_segments = _depth_segments(site, source.depth, best_interface)
        target_segments = _depth_segments(site, target_depth, best_interface)
        source_horizontal, source_time = _ray_terms(source_segments, best_p)
        target_horizontal, target_time = _ray_terms(target_segments, best_p)
        x_source_at_interface = source.x + sign * float(source_horizontal)
        x_target_at_interface = target_x - sign * float(target_horizontal)
        depth_cursor = source.depth
        x_cursor = source.x
        for segment in source_segments:
            argument = min(best_p * segment.vs, 1.0 - 1e-15)
            root = math.sqrt(max(1.0 - argument * argument, 1e-30))
            cumulative_time += segment.thickness / (segment.vs * root)
            x_cursor += sign * segment.thickness * argument / root
            depth_cursor = segment.bottom
            path.append(
                {
                    "x": float(x_cursor),
                    "z": float(depth_cursor),
                    "t": float(cumulative_time),
                }
            )
        path.append(
            {
                "x": float(x_target_at_interface),
                "z": float(best_interface),
                "t": float(cumulative_time + abs(x_target_at_interface - x_source_at_interface) / head_velocity),
            }
        )
        cumulative_time = path[-1]["t"]
        x_cursor = x_target_at_interface
        for segment in reversed(target_segments):
            argument = min(best_p * segment.vs, 1.0 - 1e-15)
            root = math.sqrt(max(1.0 - argument * argument, 1e-30))
            cumulative_time += segment.thickness / (segment.vs * root)
            x_cursor += sign * segment.thickness * argument / root
            depth_cursor = segment.top
            path.append(
                {
                    "x": float(x_cursor),
                    "z": float(depth_cursor),
                    "t": float(cumulative_time),
                }
            )
        path[-1]["x"] = float(target_x)
        path[-1]["z"] = float(target_depth)
        path[-1]["t"] = best_time

    segments_output = []
    for segment in direct_segments:
        angle = math.degrees(math.asin(min(0.999999, best_p * segment.vs)))
        segments_output.append(
            {
                "layer_id": segment.layer_id,
                "from_depth": float(segment.top),
                "to_depth": float(segment.bottom),
                "thickness": float(segment.thickness),
                "vs": float(segment.vs),
                "incidence_angle_deg": float(angle),
                "horizontal_distance": float(
                    segment.thickness * best_p * segment.vs
                    / math.sqrt(max(1.0 - (best_p * segment.vs) ** 2, 1e-30))
                ),
            }
        )
    return {
        "mode": best_mode,
        "travel_time": float(best_time),
        "ray_parameter": float(best_p),
        "interface_depth": best_interface,
        "source": {"x": float(source.x), "depth": float(source.depth)},
        "receiver": {"x": float(target_x), "depth": float(target_depth)},
        "failure": False,
        "path": path,
        "segments": segments_output if best_mode == "direct" else [],
    }


def auxiliary_depths(site: Site, source: Source, z_values: Sequence[float]) -> np.ndarray:
    values = set(float(value) for value in z_values)
    values.add(float(source.depth))
    for interface in site.interfaces:
        values.add(float(interface))
    return np.array(sorted(values), dtype=float)


def build_travel_field(project: Project, selected_rows: np.ndarray | None = None) -> TravelField:
    """Build the radial first-arrival field on the display grid."""
    x_values = np.asarray(project.grid.x_values(), dtype=float)
    z_values = np.asarray(project.grid.z_values(), dtype=float)
    z_samples = auxiliary_depths(project.site, project.source, z_values)
    offsets = np.abs(x_values - project.source.x)
    distances = np.unique(np.round(offsets, decimals=12))
    sample_times = travel_times_for_depths(
        project.site,
        project.source.depth,
        z_samples,
        distances,
    )
    grid_times = np.empty((z_values.size, x_values.size), dtype=float)
    for row, z_value in enumerate(z_values):
        sample_row = int(np.argmin(np.abs(z_samples - z_value)))
        row_times = sample_times[sample_row]
        for column, x_value in enumerate(x_values):
            distance = abs(float(x_value) - project.source.x)
            grid_times[row, column] = np.interp(distance, distances, row_times)
    return TravelField(
        x_values=x_values,
        z_values=z_values,
        z_samples=z_samples,
        distances=distances,
        sample_times=sample_times,
        grid_times=grid_times,
        source_x=project.source.x,
        source_depth=project.source.depth,
    )


def interpolate_travel_time(field: TravelField, depth: float, distance: float) -> float:
    if distance < 0.0:
        distance = -distance
    if distance > field.distances[-1] + 1e-9:
        raise ValueError("requested distance outside travel field")
    row_values = np.array(
        [np.interp(distance, field.distances, row) for row in field.sample_times]
    )
    return float(np.interp(depth, field.z_samples, row_values))


def row_travel_times(field: TravelField, depth: float) -> np.ndarray:
    row_values = np.empty(len(field.distances), dtype=float)
    for index, distance in enumerate(field.distances):
        row_values[index] = float(
            np.interp(depth, field.z_samples, field.sample_times[:, index])
        )
    return row_values
