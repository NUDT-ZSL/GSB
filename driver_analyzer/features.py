from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import AnalysisConfig


@dataclass
class FeatureCache:
    histograms: np.ndarray
    edge_density: np.ndarray
    edge_strength: np.ndarray
    luma_mean: np.ndarray
    motion_residual: np.ndarray
    hist_distance: np.ndarray
    hist_l1: np.ndarray
    edge_change: np.ndarray
    motion_vx: np.ndarray
    motion_vy: np.ndarray
    motion_shear: np.ndarray
    lane_shift: np.ndarray
    grid_vx: np.ndarray
    grid_vy: np.ndarray
    grid_residual: np.ndarray
    block_rows: int
    block_cols: int

    @property
    def frame_count(self) -> int:
        return int(self.histograms.shape[0])

    def save(self, path: str | Path, compressed: bool = True) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        arrays: dict[str, np.ndarray] = {
            "histograms": self.histograms,
            "edge_density": self.edge_density,
            "edge_strength": self.edge_strength,
            "luma_mean": self.luma_mean,
            "motion_residual": self.motion_residual,
            "hist_distance": self.hist_distance,
            "hist_l1": self.hist_l1,
            "edge_change": self.edge_change,
            "motion_vx": self.motion_vx,
            "motion_vy": self.motion_vy,
            "motion_shear": self.motion_shear,
            "lane_shift": self.lane_shift,
            "grid_vx": self.grid_vx,
            "grid_vy": self.grid_vy,
            "grid_residual": self.grid_residual,
        }
        if compressed:
            np.savez_compressed(path, **arrays)
        else:
            np.savez(path, **arrays)

    @classmethod
    def load(cls, path: str | Path) -> "FeatureCache":
        with np.load(Path(path), allow_pickle=False) as data:
            values = {name: data[name] for name in data.files}
        return cls(
            histograms=values["histograms"],
            edge_density=values["edge_density"],
            edge_strength=values["edge_strength"],
            luma_mean=values["luma_mean"],
            motion_residual=values["motion_residual"],
            hist_distance=values["hist_distance"],
            hist_l1=values["hist_l1"],
            edge_change=values["edge_change"],
            motion_vx=values["motion_vx"],
            motion_vy=values["motion_vy"],
            motion_shear=values["motion_shear"],
            lane_shift=values["lane_shift"],
            grid_vx=values["grid_vx"],
            grid_vy=values["grid_vy"],
            grid_residual=values["grid_residual"],
            block_rows=int(values["grid_residual"].shape[1]),
            block_cols=int(values["grid_residual"].shape[2]),
        )


@dataclass
class MetricTable:
    hist_distance: np.ndarray
    hist_l1: np.ndarray
    edge_density_current: np.ndarray
    edge_density_previous: np.ndarray
    edge_change: np.ndarray
    motion_residual: np.ndarray
    motion_vx: np.ndarray
    motion_vy: np.ndarray
    motion_shear: np.ndarray
    lane_shift: np.ndarray
    hist_score: np.ndarray
    edge_score: np.ndarray
    motion_score: np.ndarray
    combined: np.ndarray
    weights: tuple[float, float, float]

    @property
    def frame_count(self) -> int:
        return int(self.combined.shape[0])


def _rgb_histograms(frames: np.ndarray, bins: int) -> np.ndarray:
    count, height, width, _ = frames.shape
    histograms = np.empty((count, bins * 3), dtype=np.float64)
    bin_edges = np.linspace(0.0, 1.0, bins + 1)
    for index in range(count):
        frame = frames[index].astype(np.float64) / 255.0
        parts: list[np.ndarray] = []
        for channel in range(3):
            values = frame[..., channel].reshape(-1)
            hist, _ = np.histogram(values, bins=bin_edges)
            hist = hist.astype(np.float64)
            hist /= max(1.0, np.sum(hist))
            parts.append(hist)
        histograms[index] = np.concatenate(parts)
    return histograms


def _edge_features(
    frames: np.ndarray, threshold: float
) -> tuple[np.ndarray, np.ndarray]:
    count = frames.shape[0]
    density = np.empty(count, dtype=np.float64)
    strength = np.empty(count, dtype=np.float64)
    for index in range(count):
        gray = (
            0.299 * frames[index, ..., 0]
            + 0.587 * frames[index, ..., 1]
            + 0.114 * frames[index, ..., 2]
        ) / 255.0
        gx = np.zeros_like(gray)
        gy = np.zeros_like(gray)
        gx[:, 1:-1] = 0.5 * (gray[:, 2:] - gray[:, :-2])
        gy[1:-1, :] = 0.5 * (gray[2:, :] - gray[:-2, :])
        magnitude = np.hypot(gx, gy)
        density[index] = float(np.mean(magnitude >= threshold))
        strength[index] = float(np.mean(magnitude))
    return density, strength


def _gray(frame: np.ndarray) -> np.ndarray:
    return (
        0.299 * frame[..., 0] + 0.587 * frame[..., 1] + 0.114 * frame[..., 2]
    ).astype(np.float64) / 255.0


def _block_match(
    previous: np.ndarray,
    current: np.ndarray,
    block_size: int,
    radius: int,
) -> tuple[
    float,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    float,
    float,
    float,
    float,
]:
    height, width = current.shape
    rows = height // block_size
    cols = width // block_size
    blocks = rows * cols
    padded = np.pad(previous, radius, mode="reflect")

    current_blocks = current.reshape(rows, block_size, cols, block_size)
    current_blocks = current_blocks.transpose(0, 2, 1, 3).reshape(blocks, -1)
    current_centered = current_blocks - current_blocks.mean(axis=1, keepdims=True)

    shift_count = (2 * radius + 1) ** 2
    costs = np.empty((shift_count, blocks), dtype=np.float64)
    dx_values = np.empty(shift_count, dtype=np.int64)
    dy_values = np.empty(shift_count, dtype=np.int64)
    cursor = 0
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            window = padded[
                radius + dy : radius + dy + height,
                radius + dx : radius + dx + width,
            ]
            shifted = window.reshape(rows, block_size, cols, block_size)
            shifted = shifted.transpose(0, 2, 1, 3).reshape(blocks, -1)
            shifted_centered = shifted - shifted.mean(axis=1, keepdims=True)
            costs[cursor] = np.mean(np.abs(current_centered - shifted_centered), axis=1)
            dx_values[cursor] = dx
            dy_values[cursor] = dy
            cursor += 1

    def subpixel_shift(vector_cost: np.ndarray) -> tuple[float, float, float]:
        cost_surface = vector_cost.reshape(2 * radius + 1, 2 * radius + 1)
        flat_index = int(np.argmin(cost_surface))
        iy, ix = np.unravel_index(flat_index, cost_surface.shape)
        dx = float(ix - radius)
        dy = float(iy - radius)
        center_cost = float(cost_surface[iy, ix])
        offset_x = 0.0
        offset_y = 0.0
        if 0 < ix < 2 * radius:
            denominator = (
                cost_surface[iy, ix - 1]
                - 2.0 * center_cost
                + cost_surface[iy, ix + 1]
            )
            if abs(denominator) > 1e-9:
                offset_x = float(
                    np.clip(
                        0.5
                        * (cost_surface[iy, ix - 1] - cost_surface[iy, ix + 1])
                        / denominator,
                        -0.5,
                        0.5,
                    )
                )
        if 0 < iy < 2 * radius:
            denominator = (
                cost_surface[iy - 1, ix]
                - 2.0 * center_cost
                + cost_surface[iy + 1, ix]
            )
            if abs(denominator) > 1e-9:
                offset_y = float(
                    np.clip(
                        0.5
                        * (cost_surface[iy - 1, ix] - cost_surface[iy + 1, ix])
                        / denominator,
                        -0.5,
                        0.5,
                    )
                )
        return dx + offset_x, dy + offset_y, center_cost

    best = np.argmin(costs, axis=0)
    best_costs = costs[best, np.arange(blocks)]
    integer_vx = dx_values[best]
    integer_vy = dy_values[best]
    cost_grid = costs.reshape(2 * radius + 1, 2 * radius + 1, blocks)
    best_iy = integer_vy + radius
    best_ix = integer_vx + radius
    block_ids = np.arange(blocks)
    center = cost_grid[best_iy, best_ix, block_ids]

    offset_x = np.zeros(blocks, dtype=np.float64)
    offset_y = np.zeros(blocks, dtype=np.float64)
    interior_x = (integer_vx > -radius) & (integer_vx < radius)
    interior_y = (integer_vy > -radius) & (integer_vy < radius)
    if np.any(interior_x):
        ids = block_ids[interior_x]
        left_cost = cost_grid[best_iy[interior_x], best_ix[interior_x] - 1, ids]
        right_cost = cost_grid[best_iy[interior_x], best_ix[interior_x] + 1, ids]
        denominator = left_cost - 2.0 * center[interior_x] + right_cost
        safe = np.abs(denominator) > 1e-9
        offset_x[interior_x] = np.where(
            safe,
            np.clip(
                0.5 * (left_cost - right_cost) / np.where(safe, denominator, 1.0),
                -0.5,
                0.5,
            ),
            0.0,
        )
    if np.any(interior_y):
        ids = block_ids[interior_y]
        top_cost = cost_grid[best_iy[interior_y] - 1, best_ix[interior_y], ids]
        bottom_cost = cost_grid[best_iy[interior_y] + 1, best_ix[interior_y], ids]
        denominator = top_cost - 2.0 * center[interior_y] + bottom_cost
        safe = np.abs(denominator) > 1e-9
        offset_y[interior_y] = np.where(
            safe,
            np.clip(
                0.5 * (top_cost - bottom_cost) / np.where(safe, denominator, 1.0),
                -0.5,
                0.5,
            ),
            0.0,
        )

    grid_vx = (integer_vx + offset_x).reshape(rows, cols)
    grid_vy = (integer_vy + offset_y).reshape(rows, cols)
    grid_residual = best_costs.reshape(rows, cols)
    global_vx, global_vy, _ = subpixel_shift(np.mean(costs, axis=1))
    block_ids_grid = np.arange(blocks).reshape(rows, cols)
    bottom_ids = block_ids_grid[int(rows * 0.58) :, :].reshape(-1)
    top_ids = block_ids_grid[
        int(rows * 0.32) : int(rows * 0.58), :
    ].reshape(-1)
    bottom_vx, _, _ = subpixel_shift(np.mean(costs[:, bottom_ids], axis=1))
    top_vx, _, _ = subpixel_shift(np.mean(costs[:, top_ids], axis=1))
    return (
        float(np.mean(best_costs)),
        grid_vx,
        grid_vy,
        grid_residual,
        global_vx,
        global_vy,
        bottom_vx,
        top_vx,
    )


def _pair_histogram_distances(histograms: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    count = histograms.shape[0]
    bhattacharyya = np.zeros(count, dtype=np.float64)
    l1 = np.zeros(count, dtype=np.float64)
    if count > 1:
        bins = histograms.shape[1] // 3
        left = histograms[:-1].reshape(-1, 3, bins)
        right = histograms[1:].reshape(-1, 3, bins)
        channel_bh = 1.0 - np.sum(np.sqrt(left * right), axis=2)
        bhattacharyya[1:] = np.mean(channel_bh, axis=1)
        channel_l1 = 0.5 * np.sum(np.abs(left - right), axis=2)
        l1[1:] = np.mean(channel_l1, axis=1)
    return np.clip(bhattacharyya, 0.0, 1.0), np.clip(l1, 0.0, 1.0)


def extract_features(frames: np.ndarray, config: AnalysisConfig) -> FeatureCache:
    if frames.ndim != 4 or frames.shape[-1] != 3:
        raise ValueError("frames must have shape (N, H, W, 3)")
    count, height, width, _ = frames.shape
    if height % config.block_size or width % config.block_size:
        raise ValueError("frame height and width must be divisible by block_size")

    histograms = _rgb_histograms(frames, config.hist_bins)
    edge_density, edge_strength = _edge_features(
        frames, config.edge_gradient_threshold
    )
    luma_mean = np.asarray(
        [float(np.mean(_gray(frame))) for frame in frames], dtype=np.float64
    )

    hist_distance, hist_l1 = _pair_histogram_distances(histograms)
    edge_change = np.zeros(count, dtype=np.float64)
    edge_change[1:] = np.abs(np.diff(edge_density))

    rows = height // config.block_size
    cols = width // config.block_size
    grid_vx = np.zeros((count, rows, cols), dtype=np.float64)
    grid_vy = np.zeros((count, rows, cols), dtype=np.float64)
    grid_residual = np.zeros((count, rows, cols), dtype=np.float64)
    motion_residual = np.zeros(count, dtype=np.float64)
    motion_vx = np.zeros(count, dtype=np.float64)
    motion_vy = np.zeros(count, dtype=np.float64)
    motion_shear = np.zeros(count, dtype=np.float64)
    lane_shift = np.zeros(count, dtype=np.float64)

    previous_gray = _gray(frames[0])
    for index in range(1, count):
        current_gray = _gray(frames[index])
        (
            residual,
            vx_grid,
            vy_grid,
            residual_grid,
            global_vx,
            global_vy,
            bottom_vx,
            top_vx,
        ) = _block_match(
            previous_gray,
            current_gray,
            config.block_size,
            config.motion_search_radius,
        )
        motion_residual[index] = residual
        grid_vx[index] = vx_grid
        grid_vy[index] = vy_grid
        grid_residual[index] = residual_grid

        motion_vx[index] = global_vx
        motion_vy[index] = global_vy
        motion_shear[index] = bottom_vx - top_vx
        lane_shift[index] = bottom_vx
        previous_gray = current_gray

    return FeatureCache(
        histograms=histograms,
        edge_density=edge_density,
        edge_strength=edge_strength,
        luma_mean=luma_mean,
        motion_residual=motion_residual,
        hist_distance=hist_distance,
        hist_l1=hist_l1,
        edge_change=edge_change,
        motion_vx=motion_vx,
        motion_vy=motion_vy,
        motion_shear=motion_shear,
        lane_shift=lane_shift,
        grid_vx=grid_vx,
        grid_vy=grid_vy,
        grid_residual=grid_residual,
        block_rows=rows,
        block_cols=cols,
    )


def build_metric_table(features: FeatureCache, config: AnalysisConfig) -> MetricTable:
    count = features.frame_count
    hist_score = features.hist_distance.copy()
    edge_score = np.clip(features.edge_change / config.edge_reference, 0.0, 1.0)
    motion_score = np.clip(
        features.motion_residual / config.motion_reference, 0.0, 1.0
    )
    weights = config.normalized_weights()
    combined = (
        weights[0] * hist_score
        + weights[1] * edge_score
        + weights[2] * motion_score
    )
    combined[0] = 0.0
    return MetricTable(
        hist_distance=features.hist_distance,
        hist_l1=features.hist_l1,
        edge_density_current=features.edge_density,
        edge_density_previous=np.concatenate(
            (features.edge_density[:1], features.edge_density[:-1])
        ),
        edge_change=features.edge_change,
        motion_residual=features.motion_residual,
        motion_vx=features.motion_vx,
        motion_vy=features.motion_vy,
        motion_shear=features.motion_shear,
        lane_shift=features.lane_shift,
        hist_score=hist_score,
        edge_score=edge_score,
        motion_score=motion_score,
        combined=combined,
        weights=weights,
    )


def metric_rows(metrics: MetricTable) -> list[dict[str, Any]]:
    """Return one self-contained metric record per frame.

    Besides the three raw components, the normalized component scores and the
    exact weighted formula are included so a row can be independently checked.
    """

    rows: list[dict[str, Any]] = []
    for index in range(metrics.frame_count):
        row: dict[str, Any] = {
            "frame": index,
            "hist_distance": float(metrics.hist_distance[index]),
            "hist_l1": float(metrics.hist_l1[index]),
            "edge_density_current": float(metrics.edge_density_current[index]),
            "edge_density_previous": float(metrics.edge_density_previous[index]),
            "edge_change": float(metrics.edge_change[index]),
            "edge_score": float(metrics.edge_score[index]),
            "motion_residual": float(metrics.motion_residual[index]),
            "motion_vx": float(metrics.motion_vx[index]),
            "motion_vy": float(metrics.motion_vy[index]),
            "motion_shear": float(metrics.motion_shear[index]),
            "lane_shift": float(metrics.lane_shift[index]),
            "motion_score": float(metrics.motion_score[index]),
            "hist_score": float(metrics.hist_score[index]),
            "combined_metric": float(metrics.combined[index]),
            "weight_hist": float(metrics.weights[0]),
            "weight_edge": float(metrics.weights[1]),
            "weight_motion": float(metrics.weights[2]),
        }
        row["formula_check"] = float(
            metrics.weights[0] * metrics.hist_score[index]
            + metrics.weights[1] * metrics.edge_score[index]
            + metrics.weights[2] * metrics.motion_score[index]
        )
        rows.append(row)
    return rows
