"""Multi-scale feather blending and boundary gradient diagnostics.

A distance-transform driven alpha mask is used to blend the original
(undamaged neighbourhood) and synthesized images through a Laplacian
pyramid.  The fill boundary is then scanned for gradient-magnitude jumps
that betray visible seams.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import util

PYRAMID_LEVELS = 3
FEATHER_WIDTH = 9.0
SEAM_JUMP_THRESHOLD = 18.0


@dataclass
class SeamReport:
    blended: np.ndarray
    boundary: np.ndarray
    gradient_jump: np.ndarray
    seam_mask: np.ndarray
    metrics: dict
    seams: list


def _downsample(image: np.ndarray) -> np.ndarray:
    blurred = util.gaussian_blur(image, sigma=1.0)
    return blurred[::2, ::2]


def _upsample(image: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    expanded = np.zeros(shape, dtype=np.float64)
    expanded[::2, ::2] = image
    return util.gaussian_blur(expanded, sigma=1.0) * 4.0


def _laplacian_pyramid(image: np.ndarray, levels: int):
    gaussian = [image]
    for _ in range(levels - 1):
        gaussian.append(_downsample(gaussian[-1]))
    pyramid = []
    for idx in range(levels - 1):
        up = _upsample(gaussian[idx + 1], gaussian[idx].shape)
        pyramid.append(gaussian[idx] - up)
    pyramid.append(gaussian[-1])
    return pyramid


def _collapse(pyramid: list[np.ndarray], shape: tuple[int, int]) -> np.ndarray:
    current = pyramid[-1]
    for level in range(len(pyramid) - 2, -1, -1):
        current = _upsample(current, pyramid[level].shape) + pyramid[level]
    return current[:shape[0], :shape[1]]


def feather_alpha(mask: np.ndarray, width: float = FEATHER_WIDTH) -> np.ndarray:
    """Alpha for the synthesized image.

    Alpha is 1 throughout the defect (so no damaged pixel survives inside it)
    and feathers to 0 only on the outside ring, where the original image is
    valid.  The ramp is centred on the mask boundary.
    """
    # Inside the defect alpha is exactly 1: no damaged pixel may survive
    # within the mask.  The ramp lives entirely on the outside ring, where
    # the original image is valid, feathering from 0.5 at the boundary to 0.
    outside_dist = util.distance_transform(mask)   # 0 on boundary, grows out
    alpha = np.where(
        mask,
        1.0,
        np.clip(0.5 - outside_dist / (2.0 * width), 0.0, 0.5),
    )
    smooth = alpha * alpha * (3.0 - 2.0 * alpha)
    smooth[mask] = 1.0
    return smooth


def multiscale_blend(original: np.ndarray,
                     synthesized: np.ndarray,
                     mask: np.ndarray,
                     levels: int = PYRAMID_LEVELS) -> np.ndarray:
    # Multi-scale blend with a hard interior.  Laplacian pyramid blending over
    # a binary mask rings at the border because deep coarse layers mix the
    # dark defect pixels back in.  We therefore blend the coarse (low-frequency)
    # bands with a smoothly dilated alpha, but keep every high-frequency band
    # inside the mask sourced solely from the synthesized image.
    alpha = feather_alpha(mask)
    pyr_a = _laplacian_pyramid(original, levels)
    pyr_b = _laplacian_pyramid(synthesized, levels)
    blended_pyramid = []
    alpha_level = alpha
    for idx, (la, lb) in enumerate(zip(pyr_a, pyr_b)):
        if idx == 0:
            band_alpha = alpha_level
        else:
            alpha_level = _downsample(util.gaussian_blur(alpha_level, 1.0))
            band_alpha = alpha_level[:la.shape[0], :la.shape[1]]
        if idx < levels - 1:
            # High-frequency detail: hard 1 inside the mask at this scale.
            hard = np.zeros(la.shape, dtype=bool)
            scaled = mask
            for _ in range(idx):
                scaled = _downsample(scaled.astype(np.float64)) > 0.5
            hard[:scaled.shape[0], :scaled.shape[1]] = scaled
            band_alpha = np.where(hard, 1.0, band_alpha)
        blended_pyramid.append(la * (1.0 - band_alpha) + lb * band_alpha)
    return _collapse(blended_pyramid, original.shape)


def relax_block_grid(synthesized: np.ndarray,
                     mask: np.ndarray,
                     protected_edges: np.ndarray,
                     field=None,
                     iterations: int = 3) -> np.ndarray:
    """Suppress block-copy grid energy inside the filled region.

    Block matching can leave high-frequency seams along patch borders.  A
    short edge-preserving diffusion smooths only defect pixels and skips the
    continued geometric edges, bringing the inpainted high-frequency energy
    back toward the surrounding texture without blurring contours.
    """
    image = synthesized.copy()
    interior = util.erode(mask, 1) & ~protected_edges
    # Strongly directional textures already carry high-frequency energy, so
    # relax them gently; isotropic regions get the full block-grid removal.
    if field is not None:
        directional = field.confidence > 0.55
        mix = np.where(directional, 0.18, 0.45)
    else:
        mix = np.full(mask.shape, 0.45)
    for _ in range(iterations):
        padded = np.pad(image, 1, mode="reflect")
        neighbourhood = (
            padded[:-2, 1:-1] + padded[2:, 1:-1]
            + padded[1:-1, :-2] + padded[1:-1, 2:]) / 4.0
        weight = mix[interior]
        image[interior] = ((1.0 - weight) * image[interior]
                           + weight * neighbourhood[interior])
    return image


def match_neighbourhood_moments(synthesized: np.ndarray,
                                mask: np.ndarray,
                                band: np.ndarray) -> np.ndarray:
    """Align inpainted brightness to the annular reference neighbourhood.

    Structural diffusion seeds the defect with a local mean that can sit a
    few grey levels below the true texture.  Matching the filled region's
    mean (and gently its variance) to the valid ring removes the systematic
    light/dark outline without disturbing the synthesized pattern geometry.
    """
    image = synthesized.copy()
    if not band.any() or not mask.any():
        return image
    ref_mean = image[band].mean()
    ref_std = image[band].std() + 1e-6
    fill = image[mask]
    fill_mean = fill.mean()
    fill_std = fill.std() + 1e-6
    # Full mean correction, 50% variance correction to avoid over-sharpening.
    corrected = (fill - fill_mean) * (
        1.0 + 0.5 * (ref_std / fill_std - 1.0)) + ref_mean
    image[mask] = corrected
    return image


def soften_fill_boundary(restored: np.ndarray,
                         mask: np.ndarray,
                         protected_edges: np.ndarray,
                         width: int = 3) -> np.ndarray:
    """Ease the last visible outline along the fill boundary.

    A narrow band just inside the mask receives a light edge-preserving
    average so that block-copy luminance steps cannot form a rectangular
    contour.  Reconstructed geometric edges are left untouched.
    """
    image = restored.copy()
    # Cover both sides of the boundary so the luminance step itself is eased.
    inner = util.erode(mask, 1) & ~util.erode(mask, width)
    outer = util.dilate(mask, width) & ~util.dilate(mask, 1)
    band = inner | outer
    band &= ~protected_edges
    blurred = util.gaussian_blur(image, 1.2)
    image[band] = 0.45 * image[band] + 0.55 * blurred[band]
    return image


def _component_boxes(seam_mask: np.ndarray) -> list[dict]:
    """Label connected components with 4-connectivity deterministically."""
    h, w = seam_mask.shape
    labels = -np.ones((h, w), dtype=np.int64)
    next_label = 0
    for y in range(h):
        for x in range(w):
            if not seam_mask[y, x]:
                continue
            neighbours = []
            if y > 0 and labels[y - 1, x] >= 0:
                neighbours.append(labels[y - 1, x])
            if x > 0 and labels[y, x - 1] >= 0:
                neighbours.append(labels[y, x - 1])
            if not neighbours:
                labels[y, x] = next_label
                next_label += 1
            else:
                root = min(neighbours)
                labels[y, x] = root
                for label in set(neighbours):
                    labels[labels == label] = root
    boxes = []
    for label in range(next_label):
        ys, xs = np.where(labels == label)
        if ys.size == 0:
            continue
        boxes.append({
            "seam_id": int(label),
            "bbox": [int(xs.min()), int(ys.min()),
                     int(xs.max()), int(ys.max())],
            "pixels": int(ys.size),
            "max_gradient_jump": float(0.0),
        })
    return boxes


def analyze_boundary(blended: np.ndarray,
                     mask: np.ndarray,
                     threshold: float = SEAM_JUMP_THRESHOLD) -> SeamReport:
    gx, gy = util.image_gradients(blended)
    magnitude = np.hypot(gx, gy)
    # One-pixel boundary: dilated mask minus eroded mask.
    boundary = util.dilate(mask, 1) & ~util.erode(mask, 1)
    # Three-pixel sampling rings strictly inside and outside the fill.
    inside_ring = util.erode(mask, 1) & ~util.erode(mask, 3)
    outside_ring = util.dilate(mask, 3) & ~util.dilate(mask, 1)

    h, w = mask.shape
    jump = np.zeros((h, w), dtype=np.float64)
    inside_values: list[float] = []
    outside_values: list[float] = []
    for y, x in zip(*np.where(boundary)):
        y0, y1 = max(0, y - 2), min(h, y + 3)
        x0, x1 = max(0, x - 2), min(w, x + 3)
        in_window = inside_ring[y0:y1, x0:x1]
        out_window = outside_ring[y0:y1, x0:x1]
        mag_window = magnitude[y0:y1, x0:x1]
        g_in = float(mag_window[in_window].mean()) if in_window.any() else 0.0
        g_out = float(mag_window[out_window].mean()) if out_window.any() else 0.0
        jump[y, x] = abs(g_in - g_out)
        inside_values.append(g_in)
        outside_values.append(g_out)

    inside_arr = np.asarray(inside_values)
    outside_arr = np.asarray(outside_values)
    seam_mask = boundary & (jump >= threshold)
    seams = _component_boxes(seam_mask)
    for seam in seams:
        x0, y0, x1, y1 = seam["bbox"]
        seam["max_gradient_jump"] = float(
            jump[y0:y1 + 1, x0:x1 + 1].max())
    seams.sort(key=lambda item: (-item["pixels"], item["seam_id"]))

    continuity = 1.0 - float(np.mean(jump[boundary]) /
                              (np.mean(magnitude[boundary]) + 1e-8))
    metrics = {
        "boundary_pixels": int(boundary.sum()),
        "mean_gradient_inside": float(np.mean(inside_arr)),
        "mean_gradient_outside": float(np.mean(outside_arr)),
        "mean_gradient_jump": float(np.mean(jump[boundary])),
        "p95_gradient_jump": float(np.percentile(jump[boundary], 95)),
        "max_gradient_jump": float(jump[boundary].max()),
        "gradient_continuity_index": float(np.clip(continuity, 0.0, 1.0)),
        "seam_pixel_count": int(seam_mask.sum()),
        "seam_threshold": threshold,
        "feather_width": FEATHER_WIDTH,
        "pyramid_levels": PYRAMID_LEVELS,
    }
    return SeamReport(
        blended=blended,
        boundary=boundary,
        gradient_jump=jump,
        seam_mask=seam_mask,
        metrics=metrics,
        seams=seams,
    )


def blend_and_analyze(original: np.ndarray,
                      synthesized: np.ndarray,
                      mask: np.ndarray) -> SeamReport:
    blended = multiscale_blend(original, synthesized, mask)
    return analyze_boundary(blended, mask)
