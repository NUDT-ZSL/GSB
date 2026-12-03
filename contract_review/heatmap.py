"""Dual-threshold heatmap segmentation into connected candidate domains."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import Box, Config


@dataclass
class HeatComponent:
    """A connected heat domain merging high-threshold seeds and mid cells."""

    component_id: str
    class_name: str
    cells: list[tuple[int, int]]
    seed_cells: list[tuple[int, int]]
    grid_box: Box
    peak: float
    peak_cell: tuple[int, int]
    peak_index: int
    high_threshold: float
    low_threshold: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "component_id": self.component_id,
            "class_name": self.class_name,
            "cells": self.cells,
            "seed_cells": self.seed_cells,
            "grid_box": self.grid_box.as_list(),
            "peak": round(self.peak, 6),
            "peak_cell": list(self.peak_cell),
            "high_threshold": self.high_threshold,
            "low_threshold": self.low_threshold,
        }


def _label_components(
    active: np.ndarray, *, connectivity: int = 8
) -> list[list[int]]:
    """Label connected grid cells with iterative BFS (grid is tiny)."""
    rows, cols = active.shape
    visited = np.zeros_like(active, dtype=bool)
    components: list[list[int]] = []
    neighbor_offsets = [
        (-1, -1), (-1, 0), (-1, 1),
        (0, -1),           (0, 1),
        (1, -1),  (1, 0),  (1, 1),
    ][: 8 if connectivity == 8 else 4]
    for start_r in range(rows):
        for start_c in range(cols):
            if not active[start_r, start_c] or visited[start_r, start_c]:
                continue
            queue: list[tuple[int, int]] = [(start_r, start_c)]
            visited[start_r, start_c] = True
            cells: list[int] = []
            while queue:
                r, c = queue.pop(0)
                cells.append(r * cols + c)
                for dr, dc in neighbor_offsets:
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < rows and 0 <= nc < cols:
                        if active[nr, nc] and not visited[nr, nc]:
                            visited[nr, nc] = True
                            queue.append((nr, nc))
            components.append(cells)
    return components


def _box_blur_grid(grid: np.ndarray, kernel: int = 3) -> np.ndarray:
    """Separable edge-replicated box blur on a small 2D grid."""
    if kernel <= 1:
        return grid
    radius = kernel // 2
    padded = np.pad(grid, radius, mode="edge")
    blurred = np.zeros_like(grid)
    count = 0
    for dr in range(kernel):
        for dc in range(kernel):
            blurred += padded[dr:dr + grid.shape[0], dc:dc + grid.shape[1]]
            count += 1
    return blurred / count


def smooth_normalize_heat(
    heat: np.ndarray, config: Config
) -> np.ndarray:
    """Smooth the grid heat and robustly rescale to [0, 1].

    Robust scaling by a high quantile (rather than the raw maximum) prevents
    a single outlier block from crushing the surrounding activation plateau,
    which is what the dual-threshold merge needs.
    """
    rows, cols = config.grid_rows, config.grid_cols
    grid = np.asarray(heat, dtype=np.float32).reshape(rows, cols)
    for _ in range(max(0, config.heat_smooth_passes)):
        grid = _box_blur_grid(grid, config.heat_smooth_kernel)
    positive = grid[grid > 0]
    if positive.size == 0:
        return np.zeros(rows * cols, dtype=np.float32)
    scale = float(np.quantile(positive, config.heat_robust_quantile))
    if scale <= 1e-8:
        scale = float(grid.max()) + 1e-8
    normalized = np.clip(grid / (scale + 1e-8), 0.0, 1.0)
    return normalized.astype(np.float32).ravel()


def segment_heatmap(
    heat: np.ndarray,
    boxes: list[Box],
    config: Config,
    class_name: str,
    *,
    page_id: str = "PAGE",
) -> list[HeatComponent]:
    """Segment one class heatmap with class-specific high/low thresholds.

    Seed blocks are cells at/above ``high``.  The active mask uses
    ``low <= heat``; every connected active domain that contains at least one
    seed is returned.  Different classes call this independently with their
    own thresholds so one class's aggressive thresholds cannot swallow the
    other class's candidates.
    """
    rows, cols = config.grid_rows, config.grid_cols
    expected = rows * cols
    if heat.shape[0] != expected or len(boxes) != expected:
        raise ValueError(
            f"heat/grid mismatch: heat={heat.shape}, boxes={len(boxes)}, grid={expected}"
        )

    high, low = config.heat_thresholds(class_name)
    grid_heat = np.asarray(heat, dtype=np.float32).reshape(rows, cols)
    seed_mask = grid_heat >= high
    active_mask = grid_heat >= low

    components: list[HeatComponent] = []
    raw_components = _label_components(active_mask, connectivity=8)
    for comp_index, cell_indices in enumerate(raw_components):
        cell_coords = [(idx // cols, idx % cols) for idx in cell_indices]
        seed_coords = [
            (r, c) for (r, c) in cell_coords if bool(seed_mask[r, c])
        ]
        if not seed_coords:
            continue
        if len(cell_coords) < config.min_component_cells and not seed_coords:
            continue

        xs0 = min(boxes[idx].x0 for idx in cell_indices)
        ys0 = min(boxes[idx].y0 for idx in cell_indices)
        xs1 = max(boxes[idx].x1 for idx in cell_indices)
        ys1 = max(boxes[idx].y1 for idx in cell_indices)
        grid_box = Box(int(xs0), int(ys0), int(xs1), int(ys1))

        peaks = [(float(grid_heat[r, c]), r, c, r * cols + c) for r, c in cell_coords]
        peak_value, peak_r, peak_c, peak_index = max(peaks, key=lambda item: item[0])

        components.append(
            HeatComponent(
                component_id=f"{page_id}:{class_name}:comp{comp_index:02d}",
                class_name=class_name,
                cells=sorted(cell_coords),
                seed_cells=sorted(seed_coords),
                grid_box=grid_box,
                peak=peak_value,
                peak_cell=(peak_r, peak_c),
                peak_index=peak_index,
                high_threshold=high,
                low_threshold=low,
            )
        )
    components.sort(key=lambda comp: comp.peak, reverse=True)
    return components
