from __future__ import annotations

import math
from typing import Any

import numpy as np

from .schema import block_id, block_index_from_rc, validate_sample
from .terrain import block_slices, block_world_bounds, terrain_arrays, world_to_block_continuous


def species_order(sample: dict[str, Any]) -> list[str]:
    vocabulary = sample.get("species_vocabulary")
    if isinstance(vocabulary, list) and vocabulary:
        order = [str(item) for item in vocabulary]
    else:
        order = sorted({str(entry["species"]) for entry in sample["vegetation"]})
    used = {str(entry["species"]) for entry in sample["vegetation"]}
    for species in sorted(used.difference(order)):
        order.append(species)
    return order


def synthesize_sun(sun_records: list[dict[str, Any]]) -> dict[str, float]:
    east_sum = 0.0
    north_sum = 0.0
    weight_sum = 0.0
    duration_sum = 0.0
    intensity_duration_sum = 0.0
    for record in sun_records:
        azimuth = math.radians(float(record["azimuth_deg"]))
        intensity = float(record["intensity"])
        duration = float(record.get("duration_hours", 1.0))
        weight = intensity * duration
        east_sum += weight * math.sin(azimuth)
        north_sum += weight * math.cos(azimuth)
        weight_sum += weight
        duration_sum += duration
        intensity_duration_sum += intensity * duration

    if weight_sum > 1e-12:
        east_component = east_sum / weight_sum
        north_component = north_sum / weight_sum
        azimuth = (math.degrees(math.atan2(east_component, north_component)) + 360.0) % 360.0
    else:
        east_component = 0.0
        north_component = 0.0
        azimuth = 0.0
    intensity_mean = intensity_duration_sum / duration_sum if duration_sum > 0 else 0.0
    return {
        "sun_azimuth_deg": float(azimuth),
        "sun_east_component": float(east_component),
        "sun_north_component": float(north_component),
        "sun_intensity": float(intensity_mean),
        "sun_weight_sum": float(weight_sum),
    }


def rectangle_overlap_area(rect_a: tuple[float, float, float, float], rect_b: tuple[float, float, float, float]) -> float:
    ax0, ax1, ay0, ay1 = rect_a
    bx0, bx1, by0, by1 = rect_b
    overlap_x = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    overlap_y = max(0.0, min(ay1, by1) - max(ay0, by0))
    return float(overlap_x * overlap_y)


def circle_rectangle_overlap_area(
    center_x: float,
    center_y: float,
    radius: float,
    rect: tuple[float, float, float, float],
    slices: int = 32,
) -> float:
    if radius <= 0:
        return 0.0
    x0, x1, y0, y1 = rect
    left = max(x0, center_x - radius)
    right = min(x1, center_x + radius)
    if right <= left:
        return 0.0
    samples = np.linspace(left, right, slices + 1)
    step = float(samples[1] - samples[0])
    area = 0.0
    for index in range(slices):
        x_mid = 0.5 * (float(samples[index]) + float(samples[index + 1]))
        chord = math.sqrt(max(0.0, radius * radius - (x_mid - center_x) ** 2))
        low = max(y0, center_y - chord)
        high = min(y1, center_y + chord)
        if high > low:
            area += (high - low) * step
    return float(area)


def entry_footprint(entry: dict[str, Any]) -> tuple[tuple[float, float, float, float], str]:
    if entry.get("shape") == "rect" or "bounds" in entry:
        x0, y0, x1, y1 = [float(v) for v in entry["bounds"]]
        return (min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)), "rect"
    center_x = float(entry["x"])
    center_y = float(entry["y"])
    radius = float(entry.get("radius", 1.0))
    return (center_x - radius, center_x + radius, center_y - radius, center_y + radius), "circle"


def _candidate_block_range(bbox: tuple[float, float, float, float], sample: dict[str, Any]) -> tuple[range, range]:
    extent = sample["terrain"]["extent"]
    block_grid = sample["block_grid"]
    x0, x1, y0, y1 = bbox
    mid_x = 0.5 * (x0 + x1)
    _, row_north = world_to_block_continuous(mid_x, y1, block_grid, extent)
    _, row_south = world_to_block_continuous(mid_x, y0, block_grid, extent)
    col_west, _ = world_to_block_continuous(x0, 0.5 * (y0 + y1), block_grid, extent)
    col_east, _ = world_to_block_continuous(x1, 0.5 * (y0 + y1), block_grid, extent)
    block_rows, block_cols = map(int, block_grid)
    col_min = max(0, int(math.floor(min(col_west, col_east))))
    col_max = min(block_cols - 1, int(math.ceil(max(col_west, col_east))))
    row_min = max(0, int(math.floor(min(row_north, row_south))))
    row_max = min(block_rows - 1, int(math.ceil(max(row_north, row_south))))
    return range(row_min, row_max + 1), range(col_min, col_max + 1)


def build_dependency_map(sample: dict[str, Any]) -> dict[str, Any]:
    block_grid = sample["block_grid"]
    extent = sample["terrain"]["extent"]
    block_rows, block_cols = map(int, block_grid)
    block_rects = [
        block_world_bounds(row, col, block_grid, extent)
        for row in range(block_rows)
        for col in range(block_cols)
    ]
    entry_to_blocks: dict[str, list[dict[str, Any]]] = {}
    block_to_entries: dict[str, list[dict[str, Any]]] = {
        block_id(index, block_grid): [] for index in range(block_rows * block_cols)
    }

    for entry in sample["vegetation"]:
        entry_id = str(entry["id"])
        bbox, footprint_kind = entry_footprint(entry)
        row_range, col_range = _candidate_block_range(bbox, sample)
        linked: list[dict[str, Any]] = []
        for row in row_range:
            for col in col_range:
                index = block_index_from_rc(row, col, block_cols)
                rect = block_rects[index]
                if footprint_kind == "rect":
                    overlap = rectangle_overlap_area(bbox, rect)
                else:
                    overlap = circle_rectangle_overlap_area(float(entry["x"]), float(entry["y"]), float(entry.get("radius", 1.0)), rect)
                block_area = (rect[1] - rect[0]) * (rect[3] - rect[2])
                if overlap <= 1e-10 or block_area <= 0:
                    continue
                fraction = overlap / block_area
                link = {
                    "block_id": block_id(index, block_grid),
                    "block_index": index,
                    "block_row": row,
                    "block_col": col,
                    "overlap_area_fraction": float(fraction),
                    "overlap_area_m2": float(overlap),
                }
                linked.append(link)
                block_to_entries[block_id(index, block_grid)].append(
                    {
                        "entry_id": entry_id,
                        "species": str(entry["species"]),
                        "density": float(entry["density"]),
                        "overlap_area_fraction": float(fraction),
                        "contribution": float(entry["density"] * fraction),
                    }
                )
        entry_to_blocks[entry_id] = linked
    return {"entry_to_blocks": entry_to_blocks, "block_to_entries": block_to_entries}


def build_conditions(sample: dict[str, Any], *, validate: bool = True) -> dict[str, Any]:
    if validate:
        sample = validate_sample(sample)
    block_grid = sample["block_grid"]
    block_rows, block_cols = map(int, block_grid)
    block_count = block_rows * block_cols
    elevation, aspect_grid, supplied_slope = terrain_arrays(sample)
    if supplied_slope is not None:
        slope_grid = supplied_slope
    else:
        from .terrain import compute_aspect_slope

        _, slope_grid = compute_aspect_slope(elevation, sample["terrain"]["extent"])

    order = species_order(sample)
    dependency = build_dependency_map(sample)
    sun = synthesize_sun(sample["sun"])
    slices = block_slices(elevation.shape, block_grid)
    elevation_min = float(np.min(elevation))
    elevation_span = float(np.max(elevation) - elevation_min) or 1.0

    feature_names = [
        "aspect_east_component",
        "aspect_north_component",
        "slope_norm",
        "elevation_norm",
        "vegetation_density",
        "sun_east_component",
        "sun_north_component",
        "sun_intensity",
    ] + [f"species_weight::{species}" for species in order]
    vectors = np.zeros((block_count, len(feature_names)), dtype=np.float64)
    records: list[dict[str, Any]] = []
    block_ids: list[str] = []

    for index, (row_slice, col_slice) in enumerate(slices):
        block_row = index // block_cols
        block_col = index % block_cols
        bid = block_id(index, block_grid)
        block_ids.append(bid)

        aspect_values = aspect_grid[row_slice, col_slice]
        aspect_east = float(np.mean(np.sin(np.radians(aspect_values))))
        aspect_north = float(np.mean(np.cos(np.radians(aspect_values))))
        aspect_deg = (math.degrees(math.atan2(aspect_east, aspect_north)) + 360.0) % 360.0
        slope_mean = float(np.mean(slope_grid[row_slice, col_slice]))
        slope_norm = min(1.0, max(0.0, slope_mean / 40.0))
        elevation_mean = float(np.mean(elevation[row_slice, col_slice]))
        elevation_norm = (elevation_mean - elevation_min) / elevation_span

        links = dependency["block_to_entries"][bid]
        species_weights = {species: 0.0 for species in order}
        density_sum = 0.0
        source_entries: list[dict[str, Any]] = []
        for link in links:
            contribution = float(link["contribution"])
            density_sum += contribution
            species = link["species"]
            if species in species_weights:
                species_weights[species] += contribution
            else:
                species_weights[species] = species_weights.get(species, 0.0) + contribution
            source_entries.append(
                {
                    "entry_id": link["entry_id"],
                    "species": species,
                    "density": float(link["density"]),
                    "overlap_area_fraction": float(link["overlap_area_fraction"]),
                    "contribution": contribution,
                }
            )
        vegetation_density = min(1.0, density_sum)

        center_bounds = block_world_bounds(block_row, block_col, block_grid, sample["terrain"]["extent"])
        center_x = 0.5 * (center_bounds[0] + center_bounds[1])
        center_y = 0.5 * (center_bounds[2] + center_bounds[3])
        vector = [
            aspect_east,
            aspect_north,
            slope_norm,
            elevation_norm,
            vegetation_density,
            sun["sun_east_component"],
            sun["sun_north_component"],
            sun["sun_intensity"],
        ] + [min(1.0, species_weights[species]) for species in order]
        vectors[index, :] = np.asarray(vector, dtype=np.float64)

        records.append(
            {
                "block_id": bid,
                "block_index": index,
                "block_row": block_row,
                "block_col": block_col,
                "param_range": {
                    "u_min": block_col / block_cols,
                    "u_max": (block_col + 1) / block_cols,
                    "v_min": block_row / block_rows,
                    "v_max": (block_row + 1) / block_rows,
                    "origin": "atlas_top_left_corner_coordinates",
                },
                "center_world": [center_x, center_y],
                "world_bounds_xyxy": [center_bounds[0], center_bounds[2], center_bounds[1], center_bounds[3]],
                "aspect_deg": float(aspect_deg),
                "aspect_component": [aspect_east, aspect_north],
                "slope_deg": slope_mean,
                "slope_norm": slope_norm,
                "elevation_mean_m": elevation_mean,
                "elevation_norm": float(elevation_norm),
                "vegetation_density": vegetation_density,
                "density_sum_raw": float(density_sum),
                "species_weights": {species: float(species_weights[species]) for species in order},
                "source_entries": source_entries,
                "sun_azimuth_deg": sun["sun_azimuth_deg"],
                "sun_component": [sun["sun_east_component"], sun["sun_north_component"]],
                "sun_intensity": sun["sun_intensity"],
                "condition_vector": [float(value) for value in vector],
            }
        )

    return {
        "format": "garden-texture-conditions/v1",
        "scheme_id": sample["scheme_id"],
        "seed": int(sample["seed"]),
        "block_grid": list(block_grid),
        "block_count": block_count,
        "tile_size": int(sample["tile_size"]),
        "feature_names": feature_names,
        "species_order": order,
        "sun_summary": sun,
        "vectors": vectors,
        "block_ids": block_ids,
        "records": records,
        "dependency": dependency,
    }
