from __future__ import annotations

import numpy as np

from .types import AnalysisParameters, FrameRecord
from .utils import (
    connected_components,
    convolve_same,
    dilate_mask,
    gaussian_kernel,
    sample_bilinear,
)


def _image_gradients(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    padded = np.pad(image, 1, mode="edge")
    gx = (
        padded[:-2, 2:]
        + 2.0 * padded[1:-1, 2:]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2.0 * padded[1:-1, :-2]
        - padded[2:, :-2]
    ) / 4.0
    gy = (
        padded[2:, :-2]
        + 2.0 * padded[2:, 1:-1]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2.0 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
    ) / 4.0
    return gx, gy


def _boundary_normals(missing: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    field = convolve_same(missing.astype(np.float64), gaussian_kernel(1.2, 4))
    gx, gy = _image_gradients(field)
    magnitude = np.hypot(gx, gy)
    nx = np.where(magnitude > 1e-8, gx / np.maximum(magnitude, 1e-8), 0.0)
    ny = np.where(magnitude > 1e-8, gy / np.maximum(magnitude, 1e-8), -1.0)
    return nx, ny


def _risk_profile(image: np.ndarray, frame: FrameRecord) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    gx, gy = _image_gradients(image)
    gradient_magnitude = np.hypot(gx, gy)
    neighbourhood_gradient = convolve_same(gradient_magnitude, gaussian_kernel(1.25, 3))
    nx, ny = _boundary_normals(frame.missing_mask)
    rows, columns = np.nonzero(frame.boundary_mask)
    if rows.size == 0:
        return (
            np.zeros_like(image, dtype=np.float32),
            np.zeros_like(image, dtype=np.float32),
            np.zeros_like(image, dtype=np.float32),
        )
    distance = 2.35
    plus_y = rows + ny[rows, columns] * distance
    plus_x = columns + nx[rows, columns] * distance
    minus_y = rows - ny[rows, columns] * distance
    minus_x = columns - nx[rows, columns] * distance
    plus_value = sample_bilinear(image, plus_y, plus_x)
    minus_value = sample_bilinear(image, minus_y, minus_x)
    normal_gradient = np.abs(plus_value - minus_value) / (2.0 * distance)
    valid_side_gradient = sample_bilinear(neighbourhood_gradient, plus_y, plus_x)
    missing_side_gradient = sample_bilinear(neighbourhood_gradient, minus_y, minus_x)
    side_mean = 0.5 * (valid_side_gradient + missing_side_gradient)
    ratio = normal_gradient / np.maximum(side_mean, 4.0e-4)
    jump = np.abs(plus_value - minus_value)

    ratio_image = np.zeros_like(image, dtype=np.float32)
    jump_image = np.zeros_like(image, dtype=np.float32)
    ratio_image[rows, columns] = ratio.astype(np.float32)
    jump_image[rows, columns] = jump.astype(np.float32)
    return ratio_image, jump_image, gradient_magnitude


def detect_seam_risks(
    frame: FrameRecord, parameters: AnalysisParameters
) -> dict[str, object]:
    before_profile = _risk_profile(frame.image.astype(np.float64) / 255.0, frame)
    ratio, jump, _ = _risk_profile(frame.repaired.astype(np.float64), frame)
    risk = frame.boundary_mask & (ratio >= parameters.seam_ratio_threshold)
    frame.seam_ratio = ratio
    frame.seam_jump = jump
    frame.seam_mask = risk

    labels, components = connected_components(risk, connectivity=8)
    regions = []
    for component_index, (ys, xs) in enumerate(components, start=1):
        if ys.size == 0:
            continue
        component_ratio = ratio[ys, xs]
        component_jump = jump[ys, xs]
        maximum_index = int(np.argmax(component_ratio))
        regions.append(
            {
                "local_component": component_index,
                "pixel_count": int(ys.size),
                "row_start": int(np.min(ys)),
                "row_end": int(np.max(ys)),
                "local_col_start": int(np.min(xs)),
                "local_col_end": int(np.max(xs)),
                "station_start_m": float(np.min(frame.station_map[xs])),
                "station_end_m": float(np.max(frame.station_map[xs])),
                "max_ratio": float(np.max(component_ratio)),
                "mean_ratio": float(np.mean(component_ratio)),
                "max_jump": float(np.max(component_jump)),
                "max_location": [int(ys[maximum_index]), int(xs[maximum_index])],
            }
        )

    before_ratio = before_profile[0][frame.boundary_mask]
    after_ratio = ratio[frame.boundary_mask]
    before_jump = before_profile[1][frame.boundary_mask]
    after_jump = jump[frame.boundary_mask]
    boundary_count = max(1, int(np.count_nonzero(frame.boundary_mask)))
    frame.seam_before_mean_ratio = float(
        np.mean(before_ratio) if before_ratio.size else 0.0
    )
    frame.seam_before_mean_jump = float(
        np.mean(before_jump) if before_jump.size else 0.0
    )
    frame.seam_after_mean_jump = float(
        np.mean(after_jump) if after_jump.size else 0.0
    )
    frame.seam_jump_reduction_fraction = (
        float(
            1.0
            - (np.mean(after_jump) + 1e-8) / (np.mean(before_jump) + 1e-8)
        )
        if before_jump.size
        else 0.0
    )
    return {
        "frame_id": frame.frame_id,
        "boundary_pixels": int(np.count_nonzero(frame.boundary_mask)),
        "risk_pixels": int(np.count_nonzero(risk)),
        "risk_ratio": float(np.count_nonzero(risk) / boundary_count),
        "max_ratio": float(np.max(ratio) if ratio.size else 0.0),
        "mean_ratio": float(np.mean(after_ratio) if after_ratio.size else 0.0),
        "before_mean_ratio": float(np.mean(before_ratio) if before_ratio.size else 0.0),
        "before_mean_jump": float(np.mean(before_jump) if before_jump.size else 0.0),
        "after_mean_jump": float(np.mean(after_jump) if after_jump.size else 0.0),
        "jump_reduction_fraction": float(
            1.0
            - (np.mean(after_jump) + 1e-8) / (np.mean(before_jump) + 1e-8)
        )
        if before_jump.size
        else 0.0,
        "regions": regions,
    }


def global_seam_segments(
    risk_canvas: np.ndarray,
    ratio_canvas: np.ndarray,
    jump_canvas: np.ndarray,
    station_grid: np.ndarray,
    source_frame_map: np.ndarray,
    source_col_map: np.ndarray,
    threshold: float,
) -> list[dict[str, object]]:
    risk = risk_canvas >= threshold
    merged_risk = dilate_mask(risk, 2)
    _, components = connected_components(merged_risk, connectivity=8)
    results = []
    for ys, xs in components:
        actual = risk[ys, xs]
        ys = ys[actual]
        xs = xs[actual]
        if ys.size < 3:
            continue
        ratios = ratio_canvas[ys, xs]
        jumps = jump_canvas[ys, xs]
        station_values = station_grid[xs]
        finite_station = station_values[np.isfinite(station_values)]
        if finite_station.size == 0:
            continue
        maximum_index = int(np.argmax(ratios))
        frame_ids = sorted(
            {
                str(source_frame_map[ys[position], xs[position]])
                for position in range(ys.size)
                if source_frame_map[ys[position], xs[position]]
            }
        )
        results.append(
            {
                "station_start_m": float(np.min(finite_station)),
                "station_end_m": float(np.max(finite_station)),
                "max_jump_ratio": float(np.max(ratios)),
                "mean_jump_ratio": float(np.mean(ratios)),
                "max_intensity_step": float(np.max(jumps)),
                "pixel_count": int(ys.size),
                "frame_ids": frame_ids,
                "max_location": {
                    "unfolded_row": int(ys[maximum_index]),
                    "unfolded_col": int(xs[maximum_index]),
                    "frame_id": str(source_frame_map[ys[maximum_index], xs[maximum_index]]),
                    "local_col": int(source_col_map[ys[maximum_index], xs[maximum_index]]),
                },
            }
        )
    results.sort(key=lambda item: (item["station_start_m"], item["station_end_m"]))
    for index, result in enumerate(results, start=1):
        result["segment_id"] = f"SR-{index:03d}"
    return results
