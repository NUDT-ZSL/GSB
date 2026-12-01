"""Pure-NumPy image resizing and visual signatures."""

from __future__ import annotations

import numpy as np


DEFAULT_WIDTH = 64
DEFAULT_HEIGHT = 48
GRID_ROWS = 3
GRID_COLS = 4
COLOR_BINS = 4
SIGNATURE_DIM = GRID_ROWS * GRID_COLS * (COLOR_BINS**3 + 1)


def resize_rgb(
    image: np.ndarray,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> np.ndarray:
    """Bilinearly resize an RGB image to a fixed width and height.

    Coordinates are sampled at pixel centres. Compared with nearest-neighbour
    scaling, bilinear scaling reduces aliasing on rounded corners and text
    blocks, at the cost of slightly softening high-frequency edges.
    """
    array = np.asarray(image)
    if array.ndim == 2:
        array = np.repeat(array[:, :, None], 3, axis=2)
    if array.ndim != 3 or array.shape[2] < 3:
        raise ValueError("expected HxW or HxWx3+ image")
    array = array[:, :, :3].astype(np.float32)
    input_height, input_width = array.shape[:2]
    if input_height == 0 or input_width == 0:
        raise ValueError("empty image")

    x = (np.arange(width, dtype=np.float32) + 0.5) * input_width / width - 0.5
    y = (
        np.arange(height, dtype=np.float32) + 0.5
    ) * input_height / height - 0.5
    x = np.clip(x, 0, input_width - 1)
    y = np.clip(y, 0, input_height - 1)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, input_width - 1)
    y1 = np.minimum(y0 + 1, input_height - 1)
    fx = (x - x0)[None, :, None]
    fy = (y - y0)[:, None, None]

    top_left = array[y0[:, None], x0[None, :]]
    top_right = array[y0[:, None], x1[None, :]]
    bottom_left = array[y1[:, None], x0[None, :]]
    bottom_right = array[y1[:, None], x1[None, :]]
    top = top_left * (1.0 - fx) + top_right * fx
    bottom = bottom_left * (1.0 - fx) + bottom_right * fx
    resized = top * (1.0 - fy) + bottom * fy
    return np.clip(resized, 0, 255).astype(np.uint8)


def visual_signature(
    image: np.ndarray,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    rows: int = GRID_ROWS,
    cols: int = GRID_COLS,
    bins: int = COLOR_BINS,
) -> np.ndarray:
    """Return a fixed-dimension grid color histogram + edge-density signature.

    Each grid cell contributes an ``bins^3`` joint RGB histogram plus one mean
    edge-density value. The final vector is L2-normalised, so cosine similarity
    is bounded and robust to image size.
    """
    resized = resize_rgb(image, width, height).astype(np.float32) / 255.0
    gray = (
        0.299 * resized[:, :, 0]
        + 0.587 * resized[:, :, 1]
        + 0.114 * resized[:, :, 2]
    )
    gx = np.abs(np.diff(gray, axis=1))
    gy = np.abs(np.diff(gray, axis=0))
    edge = np.zeros_like(gray)
    edge[:, :-1] += gx
    edge[:-1, :] += gy

    quantized = np.minimum((resized * bins).astype(np.int32), bins - 1)
    cell_values: list[float] = []
    row_edges = np.linspace(0, height, rows + 1, dtype=int)
    col_edges = np.linspace(0, width, cols + 1, dtype=int)
    for row in range(rows):
        for col in range(cols):
            cell = quantized[
                row_edges[row] : row_edges[row + 1],
                col_edges[col] : col_edges[col + 1],
            ]
            flat = (
                cell[:, :, 0] * bins * bins
                + cell[:, :, 1] * bins
                + cell[:, :, 2]
            ).reshape(-1)
            histogram = np.bincount(flat, minlength=bins**3).astype(np.float32)
            histogram /= max(float(histogram.sum()), 1.0)
            cell_values.extend(histogram.tolist())
            edge_cell = edge[
                row_edges[row] : row_edges[row + 1],
                col_edges[col] : col_edges[col + 1],
            ]
            cell_values.append(float(edge_cell.mean()))
    signature = np.asarray(cell_values, dtype=np.float32)
    norm = float(np.linalg.norm(signature))
    if norm > 0:
        signature /= norm
    return signature


def cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    left = np.asarray(left, dtype=np.float32)
    right = np.asarray(right, dtype=np.float32)
    if left.shape != right.shape:
        raise ValueError("visual signatures have different dimensions")
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator == 0:
        return 0.0
    return float(np.clip(np.dot(left, right) / denominator, 0.0, 1.0))
