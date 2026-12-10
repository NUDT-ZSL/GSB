#!/usr/bin/env python3
"""Shared binary contracts and independent reference construction for DFK."""

from __future__ import annotations

import math
import struct
from pathlib import Path

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

MASK_MAGIC = b"DFKMASK1"
REF_MAGIC = b"DFKREF1\n"
OUT_MAGIC = b"DFKOUT1\n"


def write_mask(path: str | Path, mask_id: str, width: int, height: int,
               categories: np.ndarray, obstacles: np.ndarray | list[tuple[int, int]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    categories = np.asarray(categories, dtype=np.int32).reshape(-1)
    if categories.size != width * height:
        raise ValueError("category grid size mismatch")
    if isinstance(obstacles, np.ndarray) and obstacles.ndim == 2 and obstacles.shape == (height, width):
        rows, cols = np.nonzero(obstacles)
        obstacle_pairs = list(zip(rows.tolist(), cols.tolist(), strict=True))
    else:
        obstacle_pairs = [(int(y), int(x)) for y, x in obstacles]

    encoded_id = mask_id.encode("utf-8")
    with path.open("wb") as handle:
        handle.write(MASK_MAGIC)
        handle.write(struct.pack("<I", 1))
        handle.write(struct.pack("<I", len(encoded_id)))
        handle.write(encoded_id)
        handle.write(struct.pack("<ii", width, height))
        handle.write(struct.pack("<I", categories.size))
        handle.write(categories.tobytes(order="C"))
        handle.write(struct.pack("<I", len(obstacle_pairs)))
        for row, col in obstacle_pairs:
            handle.write(struct.pack("<ii", row, col))


def write_reference(path: str | Path, ref_id: str, width: int, height: int,
                    distance_sq: np.ndarray, owner_y: np.ndarray, owner_x: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    distance_sq = np.asarray(distance_sq, dtype=np.int32).reshape(-1)
    owner_y = np.asarray(owner_y, dtype=np.int32).reshape(-1)
    owner_x = np.asarray(owner_x, dtype=np.int32).reshape(-1)
    encoded_id = ref_id.encode("utf-8")
    with path.open("wb") as handle:
        handle.write(REF_MAGIC)
        handle.write(struct.pack("<I", 1))
        handle.write(struct.pack("<I", len(encoded_id)))
        handle.write(encoded_id)
        handle.write(struct.pack("<ii", width, height))
        handle.write(distance_sq.tobytes(order="C"))
        handle.write(owner_y.tobytes(order="C"))
        handle.write(owner_x.tobytes(order="C"))


def read_full_output(path: str | Path) -> tuple[int, int, np.ndarray, np.ndarray]:
    data = Path(path).read_bytes()
    offset = 0
    if data[offset:offset + 8] != OUT_MAGIC:
        raise ValueError(f"bad output magic: {path}")
    offset += 8
    width, height = struct.unpack_from("<ii", data, offset)
    offset += 8
    count = width * height
    distance = np.frombuffer(data, dtype="<i4", count=count, offset=offset).copy()
    offset += count * 4
    owner_index = np.frombuffer(data, dtype="<i4", count=count, offset=offset).copy()
    return width, height, distance.reshape(height, width), owner_index.reshape(height, width)


def read_reference(path: str | Path) -> tuple[str, int, int, np.ndarray, np.ndarray, np.ndarray]:
    data = Path(path).read_bytes()
    offset = 0
    if data[offset:offset + 8] != REF_MAGIC:
        raise ValueError(f"bad reference magic: {path}")
    offset += 8
    version = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    if version != 1:
        raise ValueError(f"unsupported reference version: {version}")
    id_length = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    ref_id = data[offset:offset + id_length].decode("utf-8")
    offset += id_length
    width, height = struct.unpack_from("<ii", data, offset)
    offset += 8
    count = width * height
    distance = np.frombuffer(data, dtype="<i4", count=count, offset=offset).reshape(height, width).copy()
    offset += count * 4
    owner_y = np.frombuffer(data, dtype="<i4", count=count, offset=offset).reshape(height, width).copy()
    offset += count * 4
    owner_x = np.frombuffer(data, dtype="<i4", count=count, offset=offset).reshape(height, width).copy()
    return ref_id, width, height, distance, owner_y, owner_x


def read_mask(path: str | Path) -> tuple[str, int, int, np.ndarray, np.ndarray]:
    data = Path(path).read_bytes()
    offset = 0
    if data[offset:offset + 8] != MASK_MAGIC:
        raise ValueError(f"bad mask magic: {path}")
    offset += 8
    version = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    if version != 1:
        raise ValueError(f"unsupported mask version: {version}")
    id_length = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    mask_id = data[offset:offset + id_length].decode("utf-8")
    offset += id_length
    width, height = struct.unpack_from("<ii", data, offset)
    offset += 8
    category_count = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    categories = np.frombuffer(data, dtype="<i4", count=category_count, offset=offset).reshape(height, width).copy()
    offset += category_count * 4
    obstacle_count = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    obstacle = np.zeros((height, width), dtype=bool)
    for _ in range(obstacle_count):
        row, col = struct.unpack_from("<ii", data, offset)
        offset += 8
        obstacle[row, col] = True
    return mask_id, width, height, categories, obstacle


def brute_canonical(obstacle: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Exhaustive row-major canonical reference, used for small masks/fallback."""
    obstacle = np.asarray(obstacle, dtype=bool)
    height, width = obstacle.shape
    distance = np.full((height, width), -1, dtype=np.int32)
    owner_y = np.full((height, width), -1, dtype=np.int32)
    owner_x = np.full((height, width), -1, dtype=np.int32)
    rows, cols = np.nonzero(obstacle)
    if rows.size == 0:
        return distance, owner_y, owner_x

    for y in range(height):
        dy = y - rows
        for x in range(width):
            dx = x - cols
            squared = dy * dy + dx * dx
            best = int(np.argmin(squared))  # nonzero() is row-major.
            distance[y, x] = int(squared[best])
            owner_y[y, x] = int(rows[best])
            owner_x[y, x] = int(cols[best])
    return distance, owner_y, owner_x


def _brute_cells(rows: np.ndarray, cols: np.ndarray, target_y: np.ndarray,
                 target_x: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    target_y = np.asarray(target_y, dtype=np.int64)
    target_x = np.asarray(target_x, dtype=np.int64)
    best_d = np.full(target_y.shape, np.iinfo(np.int64).max, dtype=np.int64)
    best_key = np.full(target_y.shape, np.iinfo(np.int64).max, dtype=np.int64)
    best_y = np.full(target_y.shape, -1, dtype=np.int32)
    best_x = np.full(target_x.shape, -1, dtype=np.int32)
    chunk = 1024
    width_key_base = 4096  # all generated masks are <=2048 wide.
    for start in range(0, target_y.size, chunk):
        sl = slice(start, min(start + chunk, target_y.size))
        cy = target_y[sl, None]
        cx = target_x[sl, None]
        dy = cy - rows[None, :].astype(np.int64)
        dx = cx - cols[None, :].astype(np.int64)
        squared = dy * dy + dx * dx
        key = rows[None, :].astype(np.int64) * width_key_base + cols[None, :]
        choose = (squared < best_d[sl, None]) | (
            (squared == best_d[sl, None]) & (key < best_key[sl, None])
        )
        # Update per target row by selecting the best obstacle column.
        for local in range(cy.shape[0]):
            candidates = np.flatnonzero(choose[local])
            if candidates.size == 0:
                continue
            j = candidates[np.argmin(squared[local, candidates])]
            # choose already encodes exact canonical comparison; use first chosen
            # after reduction by key/distance.
            vals = [(int(squared[local, j2]), int(key[local, j2]), j2)
                    for j2 in candidates]
            dval, _keyval, jbest = min(vals, key=lambda item: (item[0], item[1]))
            global_index = start + local
            best_d[global_index] = dval
            best_key[global_index] = int(key[local, jbest])
            best_y[global_index] = int(rows[jbest])
            best_x[global_index] = int(cols[jbest])
    return best_d.astype(np.int32), best_y, best_x


def canonical_reference(obstacle: np.ndarray, *, force_brute: bool = False,
                        k_candidates: int = 32) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return canonical squared distance and owner coordinates.

    SciPy supplies the independent exact Euclidean minimum. A KD-tree candidate
    set resolves all ties under row-major ordering; any cell with a possible
    truncated tie set is resolved by exhaustive geometry.
    """
    obstacle = np.asarray(obstacle, dtype=bool)
    height, width = obstacle.shape
    rows, cols = np.nonzero(obstacle)
    if rows.size == 0:
        return (np.full((height, width), -1, dtype=np.int32),
                np.full((height, width), -1, dtype=np.int32),
                np.full((height, width), -1, dtype=np.int32))

    if force_brute or height * width <= 4096 or rows.size * height * width <= 20_000_000:
        return brute_canonical(obstacle)

    distances_float, indices = ndimage.distance_transform_edt(
        ~obstacle, return_distances=True, return_indices=True
    )
    sci_y = indices[0].astype(np.int64)
    sci_x = indices[1].astype(np.int64)
    distance = ((np.arange(height)[:, None] - sci_y) ** 2 +
                (np.arange(width)[None, :] - sci_x) ** 2).astype(np.int32)
    owner_y = np.full((height, width), -1, dtype=np.int32)
    owner_x = np.full((height, width), -1, dtype=np.int32)

    tree = cKDTree(np.column_stack((rows.astype(np.float64), cols.astype(np.float64))))
    grid_y, grid_x = np.indices((height, width))
    flat_y = grid_y.ravel()
    flat_x = grid_x.ravel()
    points = np.column_stack((flat_y, flat_x)).astype(np.float64)
    k = min(k_candidates, int(rows.size))
    _query_distance, query_index = tree.query(points, k=k, workers=-1)
    if k == 1:
        query_index = query_index[:, None]

    flat_d = distance.ravel()
    candidate_rows = rows[query_index].astype(np.int64)
    candidate_cols = cols[query_index].astype(np.int64)
    candidate_d = ((flat_y[:, None] - candidate_rows) ** 2 +
                   (flat_x[:, None] - candidate_cols) ** 2)
    tied = candidate_d == flat_d[:, None]
    candidate_key = candidate_rows * width + candidate_cols
    selection_key = np.where(tied, candidate_key, np.iinfo(np.int64).max)
    chosen_local = np.argmin(selection_key, axis=1)
    cell_index = np.arange(height * width)
    owner_y.ravel()[:] = candidate_rows[cell_index, chosen_local].astype(np.int32)
    owner_x.ravel()[:] = candidate_cols[cell_index, chosen_local].astype(np.int32)

    overflow = ~np.any(tied, axis=1)
    if k == k_candidates:
        overflow |= candidate_d[:, -1] == flat_d

    if np.any(overflow):
        target_y = flat_y[overflow]
        target_x = flat_x[overflow]
        d_fallback, y_fallback, x_fallback = _brute_cells(rows, cols, target_y, target_x)
        overflow_indices = np.flatnonzero(overflow)
        owner_y.ravel()[overflow_indices] = y_fallback
        owner_x.ravel()[overflow_indices] = x_fallback
        distance.ravel()[overflow_indices] = d_fallback

    return distance, owner_y, owner_x


def tie_cells(obstacle: np.ndarray) -> np.ndarray:
    """Boolean mask of cells having at least two nearest obstacle cells."""
    obstacle = np.asarray(obstacle, dtype=bool)
    height, width = obstacle.shape
    rows, cols = np.nonzero(obstacle)
    if rows.size < 2:
        return np.zeros((height, width), dtype=bool)
    result = np.zeros((height, width), dtype=bool)
    for y in range(height):
        dy = y - rows
        for x in range(width):
            squared = dy * dy + (x - cols) * (x - cols)
            minimum = squared.min()
            if np.count_nonzero(squared == minimum) >= 2:
                result[y, x] = True
    return result


def deterministic_random_mask(width: int, height: int, ratio: float,
                              seed: int, *, pattern: str = "random") -> np.ndarray:
    rng = np.random.default_rng(seed)
    obstacle = rng.random((height, width)) < ratio
    if pattern == "islands":
        obstacle[:] = False
        cluster_count = max(8, int(width * height * ratio / 12))
        for _ in range(cluster_count):
            cy = int(rng.integers(0, height))
            cx = int(rng.integers(0, width))
            radius = int(rng.integers(0, 4))
            yy, xx = np.ogrid[-radius:radius + 1, -radius:radius + 1]
            disk = yy * yy + xx * xx <= radius * radius + 1
            y0 = max(0, cy - radius)
            x0 = max(0, cx - radius)
            y1 = min(height, cy + radius + 1)
            x1 = min(width, cx + radius + 1)
            sy0 = y0 - (cy - radius)
            sx0 = x0 - (cx - radius)
            obstacle[y0:y1, x0:x1] |= disk[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
        for _ in range(max(1, width // 16)):
            edge = int(rng.integers(0, 4))
            if edge == 0:
                obstacle[0, int(rng.integers(0, width))] = True
            elif edge == 1:
                obstacle[-1, int(rng.integers(0, width))] = True
            elif edge == 2:
                obstacle[int(rng.integers(0, height)), 0] = True
            else:
                obstacle[int(rng.integers(0, height)), -1] = True
    elif pattern == "edge_ring":
        obstacle[:] = False
        thickness = max(1, int(round(min(width, height) * ratio)))
        obstacle[:thickness, :] = True
        obstacle[-thickness:, :] = True
        obstacle[:, :thickness] = True
        obstacle[:, -thickness:] = True
    elif pattern == "empty":
        obstacle[:] = False
    elif pattern == "single":
        obstacle[:] = False
        obstacle[height // 2, width // 2] = True
    return obstacle
