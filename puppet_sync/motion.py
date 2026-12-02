"""Block motion estimation and bidirectional motion-compensated interpolation."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def block_motion_vectors(
    source: np.ndarray,
    reference: np.ndarray,
    block_size: int = 8,
    search_radius: int = 6,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Estimate integer block vectors from ``source`` blocks into ``reference``.

    Candidate offsets are vectorized across every block. Returned vector layout
    is ``(ny, nx, 2)`` with channels ``(dx, dy)``.
    """

    if source.shape != reference.shape:
        raise ValueError(f"frame shapes differ: {source.shape} != {reference.shape}")
    height, width, channels = source.shape
    ny = math.ceil(height / block_size)
    nx = math.ceil(width / block_size)
    needed_h = ny * block_size
    needed_w = nx * block_size
    if needed_h != height or needed_w != width:
        raise ValueError("motion estimator requires dimensions divisible by block_size")

    radius = int(search_radius)
    source_pad = np.pad(source.astype(np.float32), ((radius, radius), (radius, radius), (0, 0)), mode="edge")
    reference_pad = np.pad(reference.astype(np.float32), ((radius, radius), (radius, radius), (0, 0)), mode="edge")

    target_blocks = source_pad[radius : radius + needed_h, radius : radius + needed_w].reshape(
        ny, block_size, nx, block_size, channels
    ).transpose(0, 2, 1, 3, 4)

    offset_count = 2 * radius + 1
    ssd_grid = np.zeros((offset_count, offset_count, ny, nx), dtype=np.float32)
    for dy in range(-radius, radius + 1):
        dy_index = dy + radius
        for dx in range(-radius, radius + 1):
            dx_index = dx + radius
            y0 = radius + dy
            x0 = radius + dx
            candidate = reference_pad[y0 : y0 + needed_h, x0 : x0 + needed_w].reshape(
                ny, block_size, nx, block_size, channels
            ).transpose(0, 2, 1, 3, 4)
            ssd = np.sum((target_blocks - candidate) ** 2, axis=(2, 3, 4), dtype=np.float32)
            ssd_grid[dy_index, dx_index] = ssd

    offset_norm = (
        np.abs(np.arange(offset_count, dtype=np.float32)[:, None] - radius)
        + np.abs(np.arange(offset_count, dtype=np.float32)[None, :] - radius)
    )
    tie_broken_ssd = ssd_grid + 1e-3 * offset_norm[:, :, None, None]
    best_flat = np.argmin(tie_broken_ssd.reshape(offset_count * offset_count, ny, nx), axis=0)
    best_dy_index, best_dx_index = np.unravel_index(best_flat, (offset_count, offset_count))
    y_grid = np.arange(ny)[:, None]
    x_grid = np.arange(nx)[None, :]
    best_ssd = ssd_grid[best_dy_index, best_dx_index, y_grid, x_grid]

    vectors = np.zeros((ny, nx, 2), dtype=np.float32)
    at_boundary = np.zeros((ny, nx), dtype=bool)
    for by in range(ny):
        for bx in range(nx):
            dy_i = int(best_dy_index[by, bx])
            dx_i = int(best_dx_index[by, bx])
            dx = dx_i - radius
            dy = dy_i - radius

            delta_dx = 0.0
            if 0 < dx_i < offset_count - 1:
                s_left = float(ssd_grid[dy_i, dx_i - 1, by, bx])
                s_center = float(ssd_grid[dy_i, dx_i, by, bx])
                s_right = float(ssd_grid[dy_i, dx_i + 1, by, bx])
                denominator = s_left - 2.0 * s_center + s_right
                if abs(denominator) > 1e-6:
                    delta_dx = float(np.clip(0.5 * (s_left - s_right) / denominator, -1.0, 1.0))

            delta_dy = 0.0
            if 0 < dy_i < offset_count - 1:
                s_up = float(ssd_grid[dy_i - 1, dx_i, by, bx])
                s_center = float(ssd_grid[dy_i, dx_i, by, bx])
                s_down = float(ssd_grid[dy_i + 1, dx_i, by, bx])
                denominator = s_up - 2.0 * s_center + s_down
                if abs(denominator) > 1e-6:
                    delta_dy = float(np.clip(0.5 * (s_up - s_down) / denominator, -1.0, 1.0))

            vectors[by, bx, 0] = dx + delta_dx
            vectors[by, bx, 1] = dy + delta_dy
            at_boundary[by, bx] = abs(dx) >= radius or abs(dy) >= radius

    return vectors, best_ssd.astype(np.float32), at_boundary


def _bilinear_sample(image: np.ndarray, map_y: np.ndarray, map_x: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    map_x = np.clip(map_x, 0.0, width - 1.001)
    map_y = np.clip(map_y, 0.0, height - 1.001)
    x0 = np.floor(map_x).astype(np.int32)
    y0 = np.floor(map_y).astype(np.int32)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    wx = (map_x - x0).astype(np.float32)[..., None]
    wy = (map_y - y0).astype(np.float32)[..., None]

    top_left = image[y0, x0, :]
    top_right = image[y0, x1, :]
    bottom_left = image[y1, x0, :]
    bottom_right = image[y1, x1, :]
    return (
        top_left * (1.0 - wy) * (1.0 - wx)
        + top_right * (1.0 - wy) * wx
        + bottom_left * wy * (1.0 - wx)
        + bottom_right * wy * wx
    )


def warp_with_block_flow(
    image: np.ndarray,
    block_vectors: np.ndarray,
    time_weight: float,
    block_size: int = 8,
) -> np.ndarray:
    """Warp an image toward an intermediate time using constant block vectors."""

    height, width, _ = image.shape
    grid_y, grid_x = np.mgrid[0:height, 0:width].astype(np.float32)
    block_y = np.minimum((grid_y.astype(np.int32) // block_size), block_vectors.shape[0] - 1)
    block_x = np.minimum((grid_x.astype(np.int32) // block_size), block_vectors.shape[1] - 1)
    displacement_x = block_vectors[block_y, block_x, 0] * float(time_weight)
    displacement_y = block_vectors[block_y, block_x, 1] * float(time_weight)
    return _bilinear_sample(image.astype(np.float32), grid_y - displacement_y, grid_x - displacement_x)


def expand_block_mask(mask: np.ndarray, height: int, width: int, block_size: int = 8) -> np.ndarray:
    expanded = np.repeat(np.repeat(mask, block_size, axis=0), block_size, axis=1)
    return expanded[:height, :width]


def interpolate_bidirectional(
    left_frame: np.ndarray,
    right_frame: np.ndarray,
    weight: float,
    *,
    block_size: int = 8,
    search_radius: int = 6,
    occlusion_diff_threshold: float = 28.0,
    consistency_tolerance_px: float = 2.0,
    me_ssd_threshold: float | None = None,
) -> dict[str, Any]:
    """Create one MC-interpolated frame and its diagnostic masks/stats."""

    if not 0.0 < weight < 1.0:
        raise ValueError("bidirectional interpolation requires 0 < weight < 1")
    height, width, channels = left_frame.shape
    if me_ssd_threshold is None:
        me_ssd_threshold = float(block_size * block_size * channels * 18.0**2)

    mv_forward, ssd_forward, boundary_forward = block_motion_vectors(
        left_frame, right_frame, block_size=block_size, search_radius=search_radius
    )
    mv_backward, ssd_backward, boundary_backward = block_motion_vectors(
        right_frame, left_frame, block_size=block_size, search_radius=search_radius
    )

    consistency_error = np.hypot(
        mv_forward[..., 0] + mv_backward[..., 0],
        mv_forward[..., 1] + mv_backward[..., 1],
    )
    consistency_bad = consistency_error > consistency_tolerance_px
    me_failed_blocks = (
        boundary_forward
        | boundary_backward
        | (ssd_forward > me_ssd_threshold)
        | (ssd_backward > me_ssd_threshold)
    )
    candidate_blocks = consistency_bad | me_failed_blocks

    prediction_left = warp_with_block_flow(left_frame, mv_forward, weight, block_size)
    prediction_right = warp_with_block_flow(right_frame, mv_backward, 1.0 - weight, block_size)
    prediction_difference = np.mean(np.abs(prediction_left - prediction_right), axis=2)

    candidate_pixels = expand_block_mask(candidate_blocks, height, width, block_size)
    conflict_pixels = expand_block_mask(consistency_bad, height, width, block_size)
    me_failure_pixels = expand_block_mask(me_failed_blocks, height, width, block_size)
    occlusion_mask = candidate_pixels & (prediction_difference > occlusion_diff_threshold)

    block_prediction_difference = prediction_difference.reshape(
        mv_forward.shape[0], block_size, mv_forward.shape[1], block_size
    ).mean(axis=(1, 3))
    reliable_blocks = (~me_failed_blocks) & (block_prediction_difference <= occlusion_diff_threshold)
    mc_confidence_pixels = expand_block_mask(reliable_blocks, height, width, block_size).astype(np.float32)

    mc_blend = 0.5 * (prediction_left + prediction_right)
    temporal_linear = (
        (1.0 - float(weight)) * left_frame.astype(np.float32)
        + float(weight) * right_frame.astype(np.float32)
    )
    blended = mc_confidence_pixels[..., None] * mc_blend + (1.0 - mc_confidence_pixels[..., None]) * temporal_linear
    output = np.clip(np.rint(blended), 0, 255).astype(np.uint8)

    forward_magnitude = np.hypot(mv_forward[..., 0], mv_forward[..., 1])
    block_count = int(mv_forward.shape[0] * mv_forward.shape[1])
    return {
        "frame": output,
        "prediction_left": np.clip(prediction_left, 0, 255).astype(np.uint8),
        "prediction_right": np.clip(prediction_right, 0, 255).astype(np.uint8),
        "occlusion_mask": occlusion_mask,
        "conflict_mask": conflict_pixels,
        "me_failure_mask": me_failure_pixels,
        "motion_vectors_forward": mv_forward.astype(np.float32),
        "motion_vectors_backward": mv_backward.astype(np.float32),
        "motion_magnitude_mean_px": float(forward_magnitude.mean()),
        "motion_magnitude_max_px": float(forward_magnitude.max()),
        "motion_vector_block_count": block_count,
        "mean_consistency_error_px": float(consistency_error.mean()),
        "max_consistency_error_px": float(consistency_error.max()),
        "conflict_block_count": int(consistency_bad.sum()),
        "conflict_block_ratio": float(consistency_bad.mean()),
        "conflict_pixel_ratio": float(conflict_pixels.mean()),
        "me_failed_block_count": int(me_failed_blocks.sum()),
        "me_failure_ratio": float(me_failed_blocks.mean()),
        "occlusion_pixel_count": int(occlusion_mask.sum()),
        "occlusion_pixel_ratio": float(occlusion_mask.mean()),
        "reliable_block_ratio": float(reliable_blocks.mean()),
        "mc_fallback_pixel_ratio": float(1.0 - mc_confidence_pixels.mean()),
        "mean_best_ssd": float(0.5 * (ssd_forward.mean() + ssd_backward.mean())),
        "prediction_diff_mean": float(prediction_difference.mean()),
        "prediction_diff_max": float(prediction_difference.max()),
    }


def box_filter_mean(image: np.ndarray, window: int = 7) -> np.ndarray:
    """Edge-padded uniform box mean used by the lightweight SSIM metric."""

    pad = window // 2
    padded = np.pad(image.astype(np.float64), pad, mode="edge")
    windows = sliding_window_view(padded, (window, window))
    return windows.mean(axis=(-2, -1))
