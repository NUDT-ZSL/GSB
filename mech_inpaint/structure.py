"""Structure-tensor texture orientation, confidence and local scale.

The structure tensor is::

    J = | J11 J12 |    J11 = G_sigma * (Ix Ix)
        | J12 J22 |    J22 = G_sigma * (Iy Iy)
                         J12 = G_sigma * (Ix Iy)

Eigenvalue coherence gives the orientation confidence; the smallest
integration scale that yields stable coherence is reported as the local
texture scale.  Flat / texture-less regions receive low confidence and are
rejected later when the sample library is built.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import util

SCALES = (1.0, 2.0, 4.0)
CONF_LOW = 0.25


@dataclass
class OrientationField:
    angle: np.ndarray          # line angle in [0, pi), radians
    confidence: np.ndarray     # 0..1 coherence based confidence
    scale: np.ndarray          # selected Gaussian integration sigma
    strength: np.ndarray       # raw coherence (lambda1-lambda2)/(lambda1+lambda2)
    gradient_magnitude: np.ndarray


def _nearest_neighbour_fill(values: np.ndarray, known: np.ndarray) -> np.ndarray:
    """Assign every unknown pixel the value of its nearest known pixel.

    A two-pass raster sweep using relative offsets reproduces nearest-label
    propagation deterministically without scipy.
    """
    h, w = values.shape
    INF = 10 ** 9
    dist = np.where(known, 0, INF).astype(np.float64)
    label = values.copy()
    offsets = ((-1, -1, 1.4142), (-1, 0, 1.0), (-1, 1, 1.4142),
               (0, -1, 1.0), (0, 1, 1.0),
               (1, -1, 1.4142), (1, 0, 1.0), (1, 1, 1.4142))

    def sweep(rows, cols):
        for y in rows:
            for x in cols:
                if known[y, x]:
                    continue
                for dy, dx, step in offsets:
                    ny, nx = y + dy, x + dx
                    if not (0 <= ny < h and 0 <= nx < w):
                        continue
                    candidate = dist[ny, nx] + step
                    if candidate < dist[y, x]:
                        dist[y, x] = candidate
                        label[y, x] = label[ny, nx]

    sweep(range(h), range(w))
    sweep(range(h - 1, -1, -1), range(w - 1, -1, -1))
    return label


def extrapolate_into_mask(field: "OrientationField",
                          mask: np.ndarray,
                          radius: int | None = None) -> "OrientationField":
    """Propagate orientation/confidence/scale into the defect region.

    The raw structure tensor inside an overwritten defect carries no valid
    texture information.  Each defect pixel inherits the orientation of its
    nearest high-confidence neighbourhood pixel (Voronoi fill), which keeps
    the local dominant direction stable; a light circular-mean smooth then
    removes blocky seams.  Confidence decays with propagation distance.
    """
    # Anchors must be strongly coherent texture.  Geometric edges can be both
    # high-confidence and perpendicular to the true brushing direction, so a
    # dominant-orientation RANSAC vote rejects them as well.
    candidate = (~mask) & (field.confidence >= 0.45)
    if candidate.sum() < 32:  # degenerate fallback
        candidate = ~mask
    votes = np.mod(field.angle[candidate], np.pi)
    hist, bin_edges = np.histogram(votes, bins=36, range=(0.0, np.pi))
    dominant_bin = int(np.argmax(hist))
    dominant_angle = 0.5 * (bin_edges[dominant_bin]
                            + bin_edges[dominant_bin + 1])
    agreement = util.angular_diff(field.angle, dominant_angle) <= np.deg2rad(20)
    known = candidate & agreement
    # Curved textures (rings, seals) lack one global direction: when the
    # dominant histogram bin is not truly dominant, keep all coherent anchors
    # and shrink the aggregation window so local curvature is preserved.
    dominant_share = hist[dominant_bin] / max(hist.sum(), 1)
    if known.sum() < 16 or dominant_share < 0.18:
        known = candidate
        fill_radius = 28
    else:
        fill_radius = 9
    if radius is not None:
        fill_radius = radius
    nearest_scale = _nearest_neighbour_fill(field.scale, known)
    nearest_conf = _nearest_neighbour_fill(field.confidence, known)
    # Coherence-weighted circular mean over a local anchor window.  Unknown
    # pixels contribute zero weight, so every defect pixel aggregates only
    # observed texture directions around it.
    weight = np.where(known, np.maximum(field.confidence, 1e-3), 0.0)
    sin2 = np.sin(2.0 * field.angle) * weight
    cos2 = np.cos(2.0 * field.angle) * weight
    kernel = util.gaussian_kernel(fill_radius / 2.0, fill_radius)
    window_sum = util.conv2d(weight, np.outer(kernel, kernel))
    sin_sum = util.conv2d(sin2, np.outer(kernel, kernel))
    cos_sum = util.conv2d(cos2, np.outer(kernel, kernel))
    valid = window_sum > 1e-8
    angle = field.angle.copy()
    wide_valid = np.zeros_like(valid)
    if (~valid & mask).any():
        # Deep defect pixels: widen the window until anchors are reachable.
        wide_radius = max(fill_radius + 12, 24)
        wide_kernel = util.gaussian_kernel(wide_radius / 2.0, wide_radius)
        wide_window = util.conv2d(weight, np.outer(wide_kernel, wide_kernel))
        wide_sin = util.conv2d(sin2, np.outer(wide_kernel, wide_kernel))
        wide_cos = util.conv2d(cos2, np.outer(wide_kernel, wide_kernel))
        wide_valid = (~valid) & (wide_window > 1e-8)
        angle[wide_valid] = np.mod(
            0.5 * np.arctan2(wide_sin[wide_valid],
                             wide_cos[wide_valid]), np.pi)
        valid |= wide_valid
    normal_valid = valid & ~wide_valid
    angle[normal_valid] = np.mod(
        0.5 * np.arctan2(sin_sum[normal_valid],
                         cos_sum[normal_valid]), np.pi)
    # Any pixel the window cannot reach falls back to nearest neighbour.
    fallback = _nearest_neighbour_fill(field.angle, known)
    angle[~valid] = fallback[~valid]
    angle[known] = field.angle[known]

    propagation = util.distance_transform(known)
    confidence = nearest_conf * np.exp(-propagation / 40.0)
    confidence[known] = field.confidence[known]
    scale = util.gaussian_blur(nearest_scale, 1.2)
    scale[known] = field.scale[known]
    return OrientationField(
        angle=angle,
        confidence=confidence,
        scale=scale,
        strength=field.strength,
        gradient_magnitude=field.gradient_magnitude,
    )


def _tensor_at_scale(image, sigma):
    gx, gy = util.image_gradients(image)
    j11 = util.gaussian_blur(gx * gx, sigma)
    j22 = util.gaussian_blur(gy * gy, sigma)
    j12 = util.gaussian_blur(gx * gy, sigma)
    trace = j11 + j22
    diff = j22 - j11
    discriminant = np.sqrt(np.maximum(diff * diff + 4.0 * j12 * j12, 0.0))
    lambda1 = 0.5 * (trace + discriminant)
    lambda2 = 0.5 * (trace - discriminant)
    strength = np.where(trace > 1e-8,
                        (lambda1 - lambda2) / np.maximum(trace, 1e-8), 0.0)
    # Dominant eigenvector (gradient normal):
    #   theta = 0.5 * atan2(2 J12, J11 - J22)
    # Texture lines are orthogonal to that normal.
    angle = np.mod(
        0.5 * np.arctan2(2.0 * j12, j11 - j22) + np.pi / 2.0, np.pi)
    return angle, strength, trace


def estimate_orientation(image: np.ndarray,
                         scales: tuple[float, ...] = SCALES) -> OrientationField:
    """Multi-scale orientation field with deterministic scale selection."""
    gx, gy = util.image_gradients(image)
    grad_mag = np.hypot(gx, gy)

    angle_layers = []
    strength_layers = []
    energy_layers = []
    for sigma in scales:
        angle, strength, trace = _tensor_at_scale(image, sigma)
        angle_layers.append(angle)
        strength_layers.append(strength)
        energy_layers.append(trace)

    strength_stack = np.stack(strength_layers, axis=0)
    # Local scale = smallest sigma whose coherence exceeds the stable
    # threshold; fall back to the sigma carrying the strongest response.
    stable = strength_stack >= CONF_LOW
    selected = np.full(image.shape, len(scales) - 1, dtype=np.int64)
    for idx in range(len(scales) - 1, -1, -1):
        selected[stable[idx]] = idx
    # Deterministic tie-break: when the finest scale is already stable it
    # always wins.
    selected[stable[0]] = 0

    yy, xx = np.mgrid[0:image.shape[0], 0:image.shape[1]]
    angle = angle_layers[0].copy()
    strength = np.take_along_axis(strength_stack,
                                  selected[None, ...], axis=0)[0]
    for idx, layer in enumerate(angle_layers):
        angle[selected == idx] = layer[selected == idx]

    # Confidence combines coherence and gradient energy so that genuinely
    # flat regions are flagged low-confidence regardless of scale.
    energy = np.take_along_axis(np.stack(energy_layers, axis=0),
                                selected[None, ...], axis=0)[0]
    energy_norm = energy / (np.percentile(energy, 95) + 1e-8)
    confidence = np.clip(strength * np.tanh(1.5 * energy_norm), 0.0, 1.0)

    scale_map = np.asarray(scales)[selected]
    return OrientationField(
        angle=np.mod(angle, np.pi),
        confidence=confidence,
        scale=scale_map,
        strength=strength,
        gradient_magnitude=grad_mag,
    )


def low_confidence_mask(field: OrientationField,
                        threshold: float = CONF_LOW) -> np.ndarray:
    return field.confidence < threshold


def field_report(field: OrientationField, region: np.ndarray | None = None) -> dict:
    conf = field.confidence[region] if region is not None else field.confidence
    ang = field.angle[region] if region is not None else field.angle
    scale = field.scale[region] if region is not None else field.scale
    return {
        "pixels": int(conf.size),
        "confidence_mean": float(np.mean(conf)),
        "confidence_p10": float(np.percentile(conf, 10)),
        "low_confidence_pixels": int(np.sum(conf < CONF_LOW)),
        "angle_deg_mean": float(np.rad2deg(np.mean(ang))),
        "angle_deg_std": float(np.rad2deg(np.std(ang))),
        "scale_histogram": {
            str(float(s)): int(np.sum(scale == s)) for s in SCALES
        },
    }
