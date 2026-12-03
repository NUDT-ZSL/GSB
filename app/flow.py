"""Pipeline optical flow: coarse-to-fine pyramid Lucas-Kanade (NumPy only)."""

from __future__ import annotations

import numpy as np

from .imaging import to_gray


def _gaussian_kernel1d(radius: int = 2, sigma: float = 1.0) -> np.ndarray:
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(offsets ** 2) / (2.0 * sigma ** 2))
    return kernel / kernel.sum()


def _separable_blur(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    height, width = image.shape
    radius = len(kernel) // 2
    padded = np.pad(image, radius, mode="reflect")
    horizontal = np.zeros_like(image)
    for offset, weight in enumerate(kernel, start=-radius):
        horizontal += weight * padded[radius:radius + height, radius + offset:radius + offset + width]
    padded_h = np.pad(horizontal, radius, mode="reflect")
    blurred = np.zeros_like(image)
    for offset, weight in enumerate(kernel, start=-radius):
        blurred += weight * padded_h[radius + offset:radius + offset + height, radius:radius + width]
    return blurred


def build_gray_pyramid(gray: np.ndarray, levels: int) -> list[np.ndarray]:
    """Return pyramid levels finest-first; each coarser level is half size."""
    pyramid = [gray.astype(np.float64)]
    kernel = _gaussian_kernel1d()
    for _ in range(max(1, levels) - 1):
        blurred = _separable_blur(pyramid[-1], kernel)
        pyramid.append(blurred[::2, ::2])
    return pyramid


def _central_gradients(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    padded = np.pad(image, 1, mode="reflect")
    gx = 0.5 * (padded[1:-1, 2:] - padded[1:-1, :-2])
    gy = 0.5 * (padded[2:, 1:-1] - padded[:-2, 1:-1])
    return gx, gy


def box_sum(image: np.ndarray, radius: int) -> np.ndarray:
    """Sum over a (2r+1) x (2r+1) window with zero outside the image."""
    height, width = image.shape
    padded = np.pad(image.astype(np.float64), radius, mode="constant", constant_values=0.0)
    cumsum = padded.cumsum(axis=0).cumsum(axis=1)
    prefix = np.pad(cumsum, ((1, 0), (1, 0)), mode="constant")
    y0 = np.arange(height)[:, None]
    x0 = np.arange(width)[None, :]
    y1 = y0 + 2 * radius + 1
    x1 = x0 + 2 * radius + 1
    return (
        prefix[y1, x1]
        - prefix[y0, x1]
        - prefix[y1, x0]
        + prefix[y0, x0]
    )


def bilinear_sample(image: np.ndarray, map_y: np.ndarray, map_x: np.ndarray) -> np.ndarray:
    height, width = image.shape
    map_y_c = np.clip(map_y, 0.0, height - 1.001)
    map_x_c = np.clip(map_x, 0.0, width - 1.001)
    y0 = np.floor(map_y_c).astype(np.int64)
    x0 = np.floor(map_x_c).astype(np.int64)
    y1 = np.minimum(y0 + 1, height - 1)
    x1 = np.minimum(x0 + 1, width - 1)
    wy = map_y_c - y0
    wx = map_x_c - x0
    return (
        image[y0, x0] * (1 - wy) * (1 - wx)
        + image[y1, x0] * wy * (1 - wx)
        + image[y0, x1] * (1 - wy) * wx
        + image[y1, x1] * wy * wx
    )


def warp_flow(image: np.ndarray, flow_u: np.ndarray, flow_v: np.ndarray) -> np.ndarray:
    """Warp ``image`` from frame-1 coordinates back toward frame-0 coordinates."""
    height, width = image.shape
    y_grid, x_grid = np.mgrid[0:height, 0:width].astype(np.float64)
    return bilinear_sample(image, y_grid + flow_v, x_grid + flow_u)


def _upsample_flow(flow: np.ndarray, target_shape: tuple[int, int]) -> np.ndarray:
    upsampled = np.repeat(np.repeat(flow, 2, axis=0), 2, axis=1) * 2.0
    target_h, target_w = target_shape
    result = np.zeros((target_h, target_w, 2), dtype=np.float64)
    copy_h = min(target_h, upsampled.shape[0])
    copy_w = min(target_w, upsampled.shape[1])
    result[:copy_h, :copy_w] = upsampled[:copy_h, :copy_w]
    return result


def lucas_kanade_flow(
    frame0: np.ndarray,
    frame1: np.ndarray,
    levels: int = 3,
    window: int = 11,
    iterations: int = 3,
) -> np.ndarray:
    """Dense flow ``(u, v)`` mapping pixels of ``frame0`` to ``frame1``.

    Returns an array of shape ``(H, W, 2)`` where channel 0 is dx (u) and
    channel 1 is dy (v), in original-image pixels per frame pair.
    """
    gray0 = to_gray(frame0).astype(np.float64)
    gray1 = to_gray(frame1).astype(np.float64)
    pyramid0 = build_gray_pyramid(gray0, levels)
    pyramid1 = build_gray_pyramid(gray1, levels)
    radius = max(1, window // 2)

    coarse_flow: np.ndarray | None = None
    for level_index in range(len(pyramid0) - 1, -1, -1):
        image0 = pyramid0[level_index]
        image1 = pyramid1[level_index]
        height, width = image0.shape
        if coarse_flow is None:
            flow = np.zeros((height, width, 2), dtype=np.float64)
        else:
            flow = _upsample_flow(coarse_flow, (height, width))

        grad_x, grad_y = _central_gradients(image0)
        for _ in range(iterations):
            flow_u = flow[..., 0]
            flow_v = flow[..., 1]
            warped1 = warp_flow(image1, flow_u, flow_v)
            temporal = warped1 - image0

            sxx = box_sum(grad_x * grad_x, radius)
            syy = box_sum(grad_y * grad_y, radius)
            sxy = box_sum(grad_x * grad_y, radius)
            sx_it = box_sum(grad_x * temporal, radius)
            sy_it = box_sum(grad_y * temporal, radius)

            determinant = sxx * syy - sxy * sxy
            safe_det = np.where(determinant > 1e-6, determinant, 1.0)
            rhs_x = -sx_it
            rhs_y = -sy_it
            delta_u = (syy * rhs_x - sxy * rhs_y) / safe_det
            delta_v = (sxx * rhs_y - sxy * rhs_x) / safe_det

            confidence = determinant > 50.0
            delta_u = np.where(confidence, np.clip(delta_u, -3.0, 3.0), 0.0)
            delta_v = np.where(confidence, np.clip(delta_v, -3.0, 3.0), 0.0)
            flow[..., 0] += delta_u
            flow[..., 1] += delta_v

        coarse_flow = flow

    assert coarse_flow is not None
    return coarse_flow


def aggregate_motion(
    flow: np.ndarray,
    support_mask: np.ndarray | None = None,
    min_magnitude: float = 0.35,
) -> tuple[float, float, int]:
    """Robust median motion vector over a support region.

    ``support_mask`` selects source-frame foreground pixels. When omitted,
    pixels with flow magnitude above ``min_magnitude`` are used.
    """
    vectors = np.asarray(flow, dtype=np.float64)[..., :2].reshape(-1, 2)
    if support_mask is not None:
        selected = np.asarray(support_mask, dtype=bool).reshape(-1)
        candidates = vectors[selected]
    else:
        magnitude = np.hypot(vectors[:, 0], vectors[:, 1])
        candidates = vectors[magnitude > min_magnitude]
    if candidates.shape[0] == 0:
        if support_mask is not None:
            magnitude = np.hypot(vectors[:, 0], vectors[:, 1])
            candidates = vectors[magnitude > min_magnitude]
    if candidates.shape[0] == 0:
        return 0.0, 0.0, 0
    median_vector = np.median(candidates, axis=0)
    return float(median_vector[0]), float(median_vector[1]), int(candidates.shape[0])
