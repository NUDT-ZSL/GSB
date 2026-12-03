"""Surface texture signature.

From the fragment's interior surface region we compute:

* ``density``  - high-frequency edge / texture density in ``[0, 1]``;
* ``dominant_orientation_deg`` - principal ridge direction (axial, 0..180);
* ``weathering`` - erosion / pit / roughness level in ``[0, 1]``;
* ``confidence`` - reliability of the signature (directional coherence,
  contrast and supported area).  Fragments below ``min_confidence`` are
  flagged ``texture_usable=False`` (weathering / dirty-surface low
  confidence) and matching falls back to shape + fracture edge only.

Features are computed on a fixed-size normalized interior crop, which makes
them insensitive to the fragment's image scale.  The orientation is also
reported relative to the contour principal axis so it is invariant to the
fragment's in-plane rotation.
"""

from __future__ import annotations

import numpy as np
from PIL import Image

from .geometry import (
    EPS,
    gaussian_smooth_1d,
    polygon_mask,
    wrap_angle_diff,
)


def _box_blur(img: np.ndarray, radius: int) -> np.ndarray:
    """Uniform box blur via cumulative sum (no scipy dependency)."""
    if radius <= 0:
        return img
    k = 2 * radius + 1
    pad = radius
    padded = np.pad(img, pad, mode="edge")
    h, w = img.shape
    integral = np.pad(padded, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    i0 = np.arange(h)[:, None]
    j0 = np.arange(w)[None, :]
    i1 = i0 + k
    j1 = j0 + k
    window_sum = (
        integral[i1, j1]
        - integral[i0, j1]
        - integral[i1, j0]
        + integral[i0, j0]
    )
    return window_sum / (k * k)


def _sobel(img: np.ndarray):
    kernel_x = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=float) / 8.0
    kernel_y = kernel_x.T

    def convolve(kernel):
        padded = np.pad(img, 1, mode="edge")
        out = np.zeros_like(img)
        for i in range(3):
            for j in range(3):
                out += kernel[i, j] * padded[i : i + img.shape[0], j : j + img.shape[1]]
        return out

    return convolve(kernel_x), convolve(kernel_y)


def _erode_mask(mask: np.ndarray, iterations: int = 2) -> np.ndarray:
    m = mask.astype(bool)
    for _ in range(iterations):
        padded = np.pad(m, 1, mode="constant", constant_values=False)
        acc = np.ones_like(m)
        for di in range(3):
            for dj in range(3):
                acc &= padded[di : di + m.shape[0], dj : dj + m.shape[1]]
        m = acc
    return m


def contour_principal_axis(polygon) -> float:
    """Principal axis angle of the contour point cloud in degrees [0, 180)."""
    pts = np.asarray(polygon, dtype=float)
    centered = pts - pts.mean(axis=0)
    cov = np.cov(centered.T)
    vals, vecs = np.linalg.eigh(cov)
    axis = vecs[:, int(np.argmax(vals))]
    angle = float(np.degrees(np.arctan2(axis[1], axis[0]))) % 180.0
    return angle


def compute_texture_signature(gray_image: np.ndarray, contour_polygon, tex_cfg: dict) -> dict:
    """Compute the texture signature for one fragment.

    ``gray_image`` is a uint8/float grayscale array in the same image
    coordinate frame as ``contour_polygon``.
    """
    size = int(tex_cfg.get("resize_size", 128))
    min_confidence = float(tex_cfg.get("min_confidence", 0.40))
    edge_thresh = float(tex_cfg.get("sobel_edge_threshold", 0.075))

    arr = np.asarray(gray_image)
    if arr.ndim == 3:
        arr = arr[..., :3].mean(axis=2)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)

    full_mask = polygon_mask(arr.shape, contour_polygon)
    interior = _erode_mask(full_mask, iterations=2)
    if int(interior.sum()) < 64:
        interior = full_mask

    ys, xs = np.where(interior)
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    crop_img = arr[y0:y1, x0:x1]
    crop_mask = interior[y0:y1, x0:x1].astype(np.uint8) * 255

    # Preserve aspect ratio with letterbox padding so orientation angles are
    # not distorted by anisotropic resizing.
    ch, cw = crop_img.shape
    fit_scale = min(size / max(ch, 1), size / max(cw, 1))
    new_w = max(1, int(round(cw * fit_scale)))
    new_h = max(1, int(round(ch * fit_scale)))
    img_resized_r = Image.fromarray(crop_img, mode="L").resize(
        (new_w, new_h), Image.BILINEAR)
    mask_resized_r = Image.fromarray(crop_mask, mode="L").resize(
        (new_w, new_h), Image.NEAREST)
    img_canvas = np.full((size, size), int(crop_img.mean()), dtype=np.uint8)
    mask_canvas = np.zeros((size, size), dtype=np.uint8)
    y0 = (size - new_h) // 2
    x0 = (size - new_w) // 2
    img_canvas[y0:y0 + new_h, x0:x0 + new_w] = np.asarray(img_resized_r)
    mask_canvas[y0:y0 + new_h, x0:x0 + new_w] = np.asarray(mask_resized_r)
    g = img_canvas.astype(float) / 255.0
    mask_resized = mask_canvas > 0.5
    if int(mask_resized.sum()) < 64:
        mask_resized = np.ones((size, size), dtype=bool)

    gx, gy = _sobel(g)
    grad_mag = np.hypot(gx, gy)

    # --- texture density ---------------------------------------------------
    edge_pixels = mask_resized & (grad_mag > edge_thresh)
    density = float(edge_pixels.sum() / max(int(mask_resized.sum()), 1))
    density = float(np.clip(density / 0.35, 0.0, 1.0))  # calibrate typical range
    mean_grad = float(grad_mag[mask_resized].mean())

    # --- dominant orientation via structure tensor -------------------------
    jxx = _box_blur(gx * gx, 3)
    jyy = _box_blur(gy * gy, 3)
    jxy = _box_blur(gx * gy, 3)
    trace = jxx + jyy
    disc = np.sqrt(np.maximum(trace * trace - 4.0 * (jxx * jyy - jxy * jxy), 0.0))
    lambda1 = (trace + disc) / 2.0
    lambda2 = (trace - disc) / 2.0
    coherence_map = (lambda1 - lambda2) / (lambda1 + lambda2 + EPS)

    # Ridge direction is perpendicular to the gradient principal direction.
    grad_orient = 0.5 * np.arctan2(2.0 * jxy, jxx - jyy)  # gradient axial angle
    ridge_orient = (grad_orient + np.pi / 2.0) % np.pi
    weights = np.clip(trace, 0, None) * mask_resized
    wsum = float(weights.sum())
    if wsum > EPS:
        # Weighted circular mean on doubled axial angles.
        ang2 = 2.0 * ridge_orient
        mean_sin = float(np.sum(weights * np.sin(ang2)))
        mean_cos = float(np.sum(weights * np.cos(ang2)))
        dominant_deg = float(np.degrees(0.5 * np.arctan2(mean_sin, mean_cos)) % 180.0)
        coherence = float(
            (coherence_map[mask_resized] * weights[mask_resized]).sum() / wsum
        )
    else:
        dominant_deg = 0.0
        coherence = 0.0

    # --- weathering / erosion ---------------------------------------------
    local_mean = _box_blur(g, 5)
    dark_pits = mask_resized & (g < local_mean - 0.06)
    pit_fraction = float(dark_pits.sum() / max(int(mask_resized.sum()), 1))
    pit_darkness = float(np.clip((local_mean[mask_resized] - g[mask_resized]).mean(),
                                 0.0, 1.0))
    hf = g - _box_blur(g, 2)
    hf_energy = float(np.sqrt((hf[mask_resized] ** 2).mean()))
    roughness = float(np.clip(hf_energy / 0.05, 0.0, 1.0))
    weathering = float(np.clip(
        0.45 * np.clip(pit_fraction / 0.10, 0.0, 1.0)
        + 0.30 * roughness
        + 0.25 * np.clip(pit_darkness / 0.05, 0.0, 1.0),
        0.0, 1.0,
    ))

    contrast = float(g[mask_resized].std())
    contrast_score = float(np.clip(contrast / 0.16, 0.0, 1.0))
    area_score = float(np.clip(int(mask_resized.sum()) / (size * size), 0.0, 1.0))
    # Confidence rewards directional order, contrast and coverage, and is
    # penalized by heavy weathering / erosion (isotropic pits and roughness).
    base_conf = 0.55 * coherence + 0.25 * contrast_score + 0.20 * area_score
    confidence = float(np.clip(base_conf * (1.0 - 0.55 * weathering), 0.0, 1.0))
    usable = confidence >= min_confidence

    axis_deg = contour_principal_axis(contour_polygon)
    rel_diff = abs(float(wrap_angle_diff(np.radians(dominant_deg - axis_deg))))
    # axial angle distance in [0, pi/2]
    orientation_rel_deg = float(np.degrees(min(rel_diff, np.pi - rel_diff)))

    signature = [
        density,
        weathering,
        1.0 - orientation_rel_deg / 90.0,  # aligned striations -> ~1
        coherence,
    ]

    return {
        "usable": bool(usable),
        "density": round(density, 6),
        "mean_gradient": round(mean_grad, 6),
        "dominant_orientation_deg": round(dominant_deg, 3),
        "contour_axis_deg": round(axis_deg, 3),
        "orientation_rel_deg": round(orientation_rel_deg, 3),
        "coherence": round(coherence, 6),
        "weathering": round(weathering, 6),
        "contrast": round(contrast, 6),
        "confidence": round(confidence, 6),
        "signature": [round(v, 6) for v in signature],
        "reason": "" if usable else "BONE_W5001_TEXTURE_LOW_CONFIDENCE",
    }


def texture_distance(sig_a: dict, sig_b: dict) -> float | None:
    """Distance between two texture signatures in ``[0, 1]``.

    Returns ``None`` when either signature is not usable.
    """
    if not sig_a.get("usable") or not sig_b.get("usable"):
        return None
    a = sig_a["signature"]
    b = sig_b["signature"]
    # signature = [density, weathering, orientation_alignment, coherence]
    d_density = abs(a[0] - b[0])
    d_weather = abs(a[1] - b[1])
    d_orient = abs(a[2] - b[2])
    d_coh = abs(a[3] - b[3])
    dist = 0.35 * d_density + 0.25 * d_weather + 0.30 * d_orient + 0.10 * d_coh
    return float(np.clip(dist, 0.0, 1.0))
