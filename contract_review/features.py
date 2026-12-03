"""Fixed-grid patch embeddings: gradient orientation histograms + gray stats."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Box, Config


@dataclass
class EmbeddingSet:
    features: np.ndarray  # (N, D) float32 raw features
    boxes: list[Box]      # pixel box per grid cell, row-major
    grid_rows: int
    grid_cols: int
    feature_dim: int
    edge_mag: np.ndarray  # (H, W) normalized gradient magnitude for later use


def grid_cell_boxes(height: int, width: int, rows: int, cols: int) -> list[Box]:
    xs = [int(round(i * width / cols)) for i in range(cols + 1)]
    ys = [int(round(i * height / rows)) for i in range(rows + 1)]
    boxes: list[Box] = []
    for r in range(rows):
        for c in range(cols):
            boxes.append(Box(xs[c], ys[r], xs[c + 1], ys[r + 1]))
    return boxes


def gradient_maps(gray_u8: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return ``(magnitude, gx, gy)`` with gradients on a 0..1 float image."""
    a = gray_u8.astype(np.float32) / 255.0
    gy, gx = np.gradient(a)
    magnitude = np.hypot(gx, gy).astype(np.float32)
    return magnitude, gx.astype(np.float32), gy.astype(np.float32)


def _hog_descriptor(
    patch: np.ndarray,
    mag: np.ndarray,
    gx: np.ndarray,
    gy: np.ndarray,
    orientations: int,
    cells_per_side: int,
) -> np.ndarray:
    angle = np.arctan2(gy, gx) % np.pi
    bin_index = np.clip(
        (angle / np.pi * orientations).astype(np.int32), 0, orientations - 1
    )
    hist_parts: list[np.ndarray] = []
    h, w = patch.shape
    for cr in range(cells_per_side):
        r0 = cr * h // cells_per_side
        r1 = (cr + 1) * h // cells_per_side
        for cc in range(cells_per_side):
            c0 = cc * w // cells_per_side
            c1 = (cc + 1) * w // cells_per_side
            bins = bin_index[r0:r1, c0:c1].ravel()
            weights = mag[r0:r1, c0:c1].ravel()
            hist = np.bincount(bins, weights=weights, minlength=orientations).astype(
                np.float32
            )
            norm = np.linalg.norm(hist) + 1e-6
            hist_parts.append(hist / norm)
    descriptor = np.concatenate(hist_parts)
    total = np.linalg.norm(descriptor) + 1e-6
    return (descriptor / total).astype(np.float32)


def _longest_run_ratio(patch_u8: np.ndarray) -> float:
    dark = patch_u8 < 160
    longest = 0
    for row in dark:
        if not bool(row.any()):
            continue
        transitions = np.flatnonzero(np.diff(np.r_[False, row, False]))
        if transitions.size >= 2:
            longest = max(longest, int((transitions[1::2] - transitions[0::2]).max()))
    return longest / max(patch_u8.shape[1], 1)


def _gray_statistics(
    patch_u8: np.ndarray, mag: np.ndarray, gx: np.ndarray, gy: np.ndarray
) -> np.ndarray:
    a = patch_u8.astype(np.float32) / 255.0
    mean = float(a.mean())
    std = float(a.std())
    p10, p50, p90 = np.percentile(a, [10, 50, 90]).astype(np.float32)
    dark_100 = float(np.mean(patch_u8 < 100))
    dark_60 = float(np.mean(patch_u8 < 60))
    edge_density = float(np.mean(mag > 0.12))
    mean_gx = float(np.mean(np.abs(gx)))
    mean_gy = float(np.mean(np.abs(gy)))
    horizontal_dominance = mean_gy / (mean_gx + 1e-6)
    ink_density = 1.0 - mean
    long_run_ratio = _longest_run_ratio(patch_u8)
    return np.array(
        [
            mean,
            std,
            float(p10),
            float(p50),
            float(p90),
            dark_100,
            dark_60,
            edge_density,
            mean_gx,
            mean_gy,
            horizontal_dominance,
            ink_density,
            long_run_ratio,
        ],
        dtype=np.float32,
    )


def embedding_dim(config: Config) -> int:
    return config.hog_orientations * (config.hog_cells ** 2) + 13


def extract_embeddings(gray_u8: np.ndarray, config: Config) -> EmbeddingSet:
    """Slice the fixed grid and build one embedding per cell."""
    if gray_u8.ndim != 2:
        raise ValueError("extract_embeddings expects a 2D grayscale array")
    height, width = gray_u8.shape
    boxes = grid_cell_boxes(height, width, config.grid_rows, config.grid_cols)
    magnitude, gx, gy = gradient_maps(gray_u8)

    vectors: list[np.ndarray] = []
    for box in boxes:
        patch = gray_u8[box.y0:box.y1, box.x0:box.x1]
        patch_mag = magnitude[box.y0:box.y1, box.x0:box.x1]
        patch_gx = gx[box.y0:box.y1, box.x0:box.x1]
        patch_gy = gy[box.y0:box.y1, box.x0:box.x1]
        hog = _hog_descriptor(
            patch,
            patch_mag,
            patch_gx,
            patch_gy,
            config.hog_orientations,
            config.hog_cells,
        )
        stats = _gray_statistics(patch, patch_mag, patch_gx, patch_gy)
        vectors.append(np.concatenate([hog, stats]))

    features = np.stack(vectors, axis=0).astype(np.float32)
    return EmbeddingSet(
        features=features,
        boxes=boxes,
        grid_rows=config.grid_rows,
        grid_cols=config.grid_cols,
        feature_dim=features.shape[1],
        edge_mag=magnitude,
    )


class StandardScaler:
    """Feature standardization fitted on training patch embeddings."""

    def __init__(self, mean: np.ndarray | None = None, std: np.ndarray | None = None):
        self.mean = (
            np.zeros(0, dtype=np.float32) if mean is None else np.asarray(mean, np.float32)
        )
        self.std = np.ones(0, dtype=np.float32) if std is None else np.asarray(std, np.float32)

    def fit(self, features: np.ndarray) -> "StandardScaler":
        self.mean = features.mean(axis=0).astype(np.float32)
        self.std = (features.std(axis=0) + 1e-6).astype(np.float32)
        return self

    def transform(self, features: np.ndarray) -> np.ndarray:
        return ((features - self.mean) / self.std).astype(np.float32)

    def to_arrays(self) -> tuple[np.ndarray, np.ndarray]:
        return self.mean, self.std

    @classmethod
    def from_arrays(cls, mean: np.ndarray, std: np.ndarray) -> "StandardScaler":
        return cls(np.asarray(mean, np.float32), np.asarray(std, np.float32))
