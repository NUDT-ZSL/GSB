from __future__ import annotations

import numpy as np


def terrain_arrays(sample: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    terrain = sample["terrain"]
    elevation = np.asarray(terrain["elevation"], dtype=np.float64)
    aspect = np.asarray(terrain["aspect"], dtype=np.float64)
    slope = None
    if terrain.get("slope") is not None:
        slope = np.asarray(terrain["slope"], dtype=np.float64)
    return elevation, aspect, slope


def grid_axes(extent: list[float] | tuple[float, float, float, float], height: int, width: int) -> tuple[np.ndarray, np.ndarray, float, float]:
    xmin, xmax, ymin, ymax = map(float, extent)
    dx = (xmax - xmin) / width
    dy = (ymax - ymin) / height
    xs = xmin + (np.arange(width, dtype=np.float64) + 0.5) * dx
    ys = ymax - (np.arange(height, dtype=np.float64) + 0.5) * dy
    return xs, ys, dx, dy


def compute_aspect_slope(
    elevation: np.ndarray,
    extent: list[float] | tuple[float, float, float, float],
) -> tuple[np.ndarray, np.ndarray]:
    """Compute downslope compass aspect and slope angle.

    Coordinates use X east and Y north. Aspect is clockwise degrees from
    north: 0 north, 90 east, 180 south, 270 west.
    """
    height, width = elevation.shape
    _, _, dx, dy = grid_axes(extent, height, width)
    dz_dy, dz_dx = np.gradient(elevation, dy, dx)
    downhill_east = -dz_dx
    downhill_north = -dz_dy
    aspect = (np.degrees(np.arctan2(downhill_east, downhill_north)) + 360.0) % 360.0
    slope = np.degrees(np.arctan(np.hypot(dz_dx, dz_dy)))
    return aspect.astype(np.float64), slope.astype(np.float64)


def block_slices(grid_shape: tuple[int, int], block_grid: tuple[int, int] | list[int]) -> list[tuple[slice, slice]]:
    height, width = grid_shape
    block_rows, block_cols = map(int, block_grid)
    result: list[tuple[slice, slice]] = []
    for row in range(block_rows):
        row_start = int(round(row * height / block_rows))
        row_end = int(round((row + 1) * height / block_rows))
        for col in range(block_cols):
            col_start = int(round(col * width / block_cols))
            col_end = int(round((col + 1) * width / block_cols))
            result.append((slice(row_start, row_end), slice(col_start, col_end)))
    return result


def block_world_bounds(
    block_row: int,
    block_col: int,
    block_grid: tuple[int, int] | list[int],
    extent: list[float] | tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Return sorted world bounds (xmin, xmax, ymin, ymax) for a block."""
    block_rows, block_cols = map(int, block_grid)
    xmin, xmax, ymin, ymax = map(float, extent)
    block_width = (xmax - xmin) / block_cols
    block_height = (ymax - ymin) / block_rows
    bx0 = xmin + block_col * block_width
    bx1 = xmin + (block_col + 1) * block_width
    # Grid row zero is the northern/top edge.
    by1 = ymax - block_row * block_height
    by0 = ymax - (block_row + 1) * block_height
    return bx0, bx1, by0, by1


def world_to_block_continuous(
    x: float,
    y: float,
    block_grid: tuple[int, int] | list[int],
    extent: list[float] | tuple[float, float, float, float],
) -> tuple[float, float]:
    block_rows, block_cols = map(int, block_grid)
    xmin, xmax, ymin, ymax = map(float, extent)
    col_coord = (x - xmin) / (xmax - xmin) * block_cols
    row_coord = (ymax - y) / (ymax - ymin) * block_rows
    return col_coord, row_coord
