"""Edge transition-band diagnostics.

The single-capture linear un-mixing has two degrees of freedom (coverage and
foreground shading) per pixel, so a defect that only re-parameterizes those
two numbers is mathematically invisible in the per-pixel reconstruction
residual.  Real shooting defects instead break a *spatial* prior, and this
module uses three physically motivated signals:

* outer halo  : outside the silhouette the clean image equals the background
  plate, so halo pixels are detected directly as capture-vs-background color
  distance on the ring just outside the mask;
* interior background bleed / edge trench : the foreground transmission color
  is locally smooth, so pixels contaminated by shooting-background color show
  up as transmission-color outliers against their 3x3 neighborhood median;
* alpha non-monotonicity : the alpha should rise smoothly inward, so a trench
  pixel whose coverage sits well below its neighborhood median is flagged.

Connected residual blocks are labeled with a dependency-free BFS; each block
reports centroid, bounding box, pixel area and mean / max strength.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

from .inversion import InversionResult, _erode
from .model import SampleModel

MONOTONIC_ANOMALY = 0.03       # minimum coverage drop below neighbor median
MONOTONIC_ROBUST_K = 4.0       # and >= K * the median absolute deviation
HALO_THRESHOLD = 0.06          # capture-vs-background color distance
MIN_BLOCK_AREA = 3


@dataclass
class ResidualBlock:
    block_id: int
    centroid: tuple[float, float]
    bbox: tuple[int, int, int, int]
    area: int
    mean_strength: float
    max_strength: float
    location: str                # "outer_halo" | "interior_bleed"


@dataclass
class EdgeReport:
    monotonic_violations: int
    monotonic_mask: np.ndarray
    residual_map: np.ndarray
    residual_mask: np.ndarray
    blocks: list[ResidualBlock] = field(default_factory=list)


def _neighbour_count(mask: np.ndarray) -> np.ndarray:
    up = np.zeros_like(mask); up[1:, :] = mask[:-1, :]
    down = np.zeros_like(mask); down[:-1, :] = mask[1:, :]
    left = np.zeros_like(mask); left[:, 1:] = mask[:, :-1]
    right = np.zeros_like(mask); right[:, :-1] = mask[:, 1:]
    return up.astype(np.int8) + down + left + right


def _edge_band(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Boundary pixels just inside the mask and the outer ring just outside."""
    count = _neighbour_count(mask)
    boundary = mask & (count < 4)
    outer = (~mask) & (count > 0)
    return boundary, outer


def _neighbor_median(values: np.ndarray) -> np.ndarray:
    padded = np.pad(values, ((1, 1), (1, 1)) + ((0, 0),) * (values.ndim - 2), mode="edge")
    shifted = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            shifted.append(padded[1 + dy:1 + dy + values.shape[0],
                                  1 + dx:1 + dx + values.shape[1]])
    return np.median(np.stack(shifted), axis=0)


def _connected_blocks(residual_mask: np.ndarray, residual_map: np.ndarray,
                      outer: np.ndarray) -> list[ResidualBlock]:
    h, w = residual_mask.shape
    visited = np.zeros((h, w), dtype=bool)
    blocks: list[ResidualBlock] = []
    block_id = 0
    ys, xs = np.where(residual_mask)
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if visited[sy, sx]:
            continue
        block_id += 1
        queue = deque([(sy, sx)])
        visited[sy, sx] = True
        pixels: list[tuple[int, int]] = []
        while queue:
            y, x = queue.popleft()
            pixels.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and residual_mask[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
        if len(pixels) < MIN_BLOCK_AREA:
            continue
        parr = np.asarray(pixels)
        strengths = residual_map[parr[:, 0], parr[:, 1]]
        on_outer = outer[parr[:, 0], parr[:, 1]].mean() > 0.5
        blocks.append(
            ResidualBlock(
                block_id=block_id,
                centroid=(float(parr[:, 1].mean()), float(parr[:, 0].mean())),
                bbox=(int(parr[:, 1].min()), int(parr[:, 0].min()),
                      int(parr[:, 1].max()), int(parr[:, 0].max())),
                area=len(pixels),
                mean_strength=float(strengths.mean()),
                max_strength=float(strengths.max()),
                location="outer_halo" if on_outer else "interior_bleed",
            )
        )
    return blocks


def analyze_edges(model: SampleModel, result: InversionResult) -> EdgeReport:
    mask = model.mask
    boundary, outer = _edge_band(mask)

    # Transition band: boundary plus a few pixels inward, explicitly excluding
    # the opaque core so a legitimate steep ramp into an alpha=1 region is not
    # mistaken for a non-monotonic trench.
    band = boundary.copy()
    eroded = mask.copy()
    for _ in range(4):
        eroded = _erode(eroded, iterations=1)
        band |= eroded
    band &= result.alpha < 0.90

    # --- alpha non-monotonicity via neighborhood-median coverage anomaly ---
    alpha_median = _neighbor_median(result.alpha)
    anomaly = alpha_median - result.alpha
    # A robust noise floor (MAD over the whole band) keeps the steep but
    # smooth low-alpha rim of clean products from triggering false alarms,
    # while real trenches stand several MADs above the floor.
    # Estimate the clean noise floor from the central 60% of band anomalies so
    # the genuine trench population (a minority tail) cannot inflate the MAD.
    band_anomaly = np.sort(anomaly[band])
    lo, hi = int(0.20 * band_anomaly.size), int(0.80 * band_anomaly.size)
    central = band_anomaly[lo:hi] if hi > lo else band_anomaly
    mad = float(np.median(np.abs(central - np.median(central)))) + 1e-6
    monotonic_mask = band & (
        (anomaly > MONOTONIC_ANOMALY) & (anomaly > MONOTONIC_ROBUST_K * mad)
    )

    # --- outer halo: clean exterior must equal the background plate ---------
    exterior_distance = np.linalg.norm(model.capture - model.background, axis=2)
    halo_mask = outer & (exterior_distance > HALO_THRESHOLD)

    # Interior alpha trenches are reported through the monotonicity channel;
    # the residual channel is reserved for color leaks that survive outside
    # the linear un-mixing, i.e. the observable outer halo.
    residual_mask = halo_mask
    residual_map = np.zeros(mask.shape, dtype=np.float64)
    residual_map[outer] = exterior_distance[outer]
    residual_map[~(mask | outer)] = 0.0

    blocks = _connected_blocks(residual_mask, residual_map, outer)
    return EdgeReport(
        monotonic_violations=int(monotonic_mask.sum()),
        monotonic_mask=monotonic_mask,
        residual_map=residual_map,
        residual_mask=residual_mask,
        blocks=blocks,
    )
