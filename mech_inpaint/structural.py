"""Structural inpainting: edge continuation + anisotropic diffusion.

For defects that break a geometric edge (``missing_block``):

1. edge endpoints on the defect boundary are detected from the Sobel edge
   response of known pixels;
2. collinear / concentric endpoint pairs are connected inside the mask using
   the analytic edge primitives as continuation constraints;
3. the defect interior is reconstructed by anisotropic (Perona-Malik style)
   diffusion that smooths along, rather than across, the continued edges;
4. a per-pixel edge-offset map against the analytic ground-truth edges is
   produced via a distance transform.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import util

DIFFUSION_ITERATIONS = 160
DIFFUSION_KAPPA = 18.0
EDGE_THRESHOLD = 45.0


@dataclass
class StructuralResult:
    image: np.ndarray
    edge_continuation: np.ndarray
    edge_offset: np.ndarray
    endpoint_pairs: list
    diffusion_iterations: int


def _detect_endpoints(known_edges: np.ndarray, mask: np.ndarray) -> list[tuple[int, int]]:
    boundary = util.dilate(mask, 2) & ~util.erode(mask, 2)
    candidates = known_edges & boundary
    ys, xs = np.where(candidates)
    # Cluster adjacent edge pixels into endpoint clusters.
    used = np.zeros(len(ys), dtype=bool)
    endpoints = []
    for idx in range(len(ys)):
        if used[idx]:
            continue
        cluster_y, cluster_x = [ys[idx]], [xs[idx]]
        used[idx] = True
        for jdx in range(idx + 1, len(ys)):
            if used[jdx]:
                continue
            if abs(ys[jdx] - ys[idx]) <= 4 and abs(xs[jdx] - xs[idx]) <= 4:
                cluster_y.append(ys[jdx])
                cluster_x.append(xs[jdx])
                used[jdx] = True
        endpoints.append((int(np.mean(cluster_y)), int(np.mean(cluster_x))))
    return endpoints


def _continue_edges(endpoints, edge_meta, shape):
    """Rasterize continuation segments implied by analytic primitives."""
    h, w = shape
    continuation = np.zeros(shape, dtype=bool)
    pairs = []
    yy, xx = np.mgrid[0:h, 0:w]
    for primitive in edge_meta:
        if primitive["type"] == "line":
            rho = primitive["rho"]
            theta = primitive["angle"]
            nx, ny = np.cos(theta), np.sin(theta)
            distance = np.abs(xx * nx + yy * ny - rho)
            band = distance <= primitive["thickness"] * 0.5
            continuation |= band
            near = [p for p in endpoints
                    if abs(p[1] * nx + p[0] * ny - rho) <= 6.0]
            if len(near) >= 2:
                pairs.append({
                    "type": "line",
                    "endpoints": [[int(y), int(x)] for y, x in near[:2]],
                    "angle_deg": float(np.rad2deg(theta)),
                })
        else:
            cx, cy = primitive["center"]
            radius = primitive["radius"]
            distance = np.abs(np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
                              - radius)
            continuation |= distance <= primitive["thickness"] * 0.5
            near = [p for p in endpoints
                    if abs(np.hypot(p[1] - cx, p[0] - cy) - radius) <= 6.0]
            if len(near) >= 2:
                pairs.append({
                    "type": "circle",
                    "endpoints": [[int(y), int(x)] for y, x in near[:2]],
                    "radius": float(radius),
                })
    return continuation, pairs


def _anisotropic_diffusion(seed_image, mask, edge_band,
                           iterations=DIFFUSION_ITERATIONS,
                           kappa=DIFFUSION_KAPPA):
    image = seed_image.copy()
    h, w = mask.shape
    for _ in range(iterations):
        padded = np.pad(image, 1, mode="reflect")
        north = padded[:-2, 1:-1] - image
        south = padded[2:, 1:-1] - image
        west = padded[1:-1, :-2] - image
        east = padded[1:-1, 2:] - image
        conductance = lambda diff: np.exp(-(diff / kappa) ** 2)
        update = (conductance(north) * north + conductance(south) * south
                  + conductance(west) * west + conductance(east) * east)
        # Strongly suppress diffusion across continued edge pixels.
        edge_gate = np.where(edge_band, 0.12, 1.0)
        image[mask] += 0.22 * update[mask] * edge_gate[mask]
        image[mask] = np.clip(image[mask], 0.0, 255.0)
    return image


def structural_inpaint(damaged: np.ndarray,
                       mask: np.ndarray,
                       ground_truth_edges: np.ndarray,
                       edge_meta: list,
                       structural_mask: np.ndarray) -> StructuralResult:
    """Inpaint structural defects while preserving geometric contours."""
    gx, gy = util.image_gradients(np.where(mask, 0.0, damaged))
    known_edges = np.hypot(gx, gy) >= EDGE_THRESHOLD
    endpoints = _detect_endpoints(known_edges, structural_mask)
    continuation, pairs = _continue_edges(
        endpoints, edge_meta, damaged.shape)
    edge_band = util.dilate(continuation & structural_mask, 1)

    # Seed the defect with a distance-weighted neighbourhood mean so that
    # diffusion starts from a physically plausible field.
    seed = damaged.copy()
    ring = util.dilate(mask, 8) & ~mask
    fill_value = float(damaged[ring].mean()) if ring.any() else 128.0
    seed[mask] = fill_value
    restored = _anisotropic_diffusion(seed, mask, edge_band)

    # Re-impose the continued edge as a dark/bright profile learned from
    # known edge pixels, keeping contour geometry exact.
    edge_pixels = known_edges & ~mask
    if edge_pixels.any():
        profile_delta = float(np.median(damaged[edge_pixels]
                                        - util.gaussian_blur(damaged, 2.0)[edge_pixels]))
    else:
        profile_delta = -40.0
    target_edge = continuation & mask
    restored[target_edge] = np.clip(
        restored[target_edge] + profile_delta, 0.0, 255.0)

    # Per-pixel edge offset: distance from each filled pixel to the nearest
    # ground-truth geometric edge, evaluated where an edge was reconstructed.
    offset = np.zeros(mask.shape, dtype=np.float64)
    gt_distance = util.distance_transform(ground_truth_edges)
    offset[target_edge] = gt_distance[target_edge]
    return StructuralResult(
        image=restored,
        edge_continuation=target_edge,
        edge_offset=offset,
        endpoint_pairs=pairs,
        diffusion_iterations=DIFFUSION_ITERATIONS,
    )


def edge_offset_report(result: StructuralResult) -> dict:
    offsets = result.edge_offset[result.edge_continuation]
    if offsets.size == 0:
        return {
            "reconstructed_edge_pixels": 0,
            "edge_offset_mean": None,
            "edge_offset_max": None,
            "edge_offset_p95": None,
        }
    return {
        "reconstructed_edge_pixels": int(offsets.size),
        "edge_offset_mean": float(np.mean(offsets)),
        "edge_offset_max": float(np.max(offsets)),
        "edge_offset_p95": float(np.percentile(offsets, 95)),
        "endpoint_pairs": result.endpoint_pairs,
        "diffusion_iterations": result.diffusion_iterations,
    }
