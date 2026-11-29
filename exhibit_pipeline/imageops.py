"""Deterministic NumPy image operations used by the processing pipeline."""

from __future__ import annotations

import numpy as np


LUMA_WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)


def clip01(image: np.ndarray) -> np.ndarray:
    return np.clip(image, 0.0, 1.0)


def to_uint8(image: np.ndarray) -> np.ndarray:
    return np.rint(clip01(image) * 255.0).astype(np.uint8)


def from_uint8(image: np.ndarray) -> np.ndarray:
    return np.asarray(image, dtype=np.float64) / 255.0


def luminance(image: np.ndarray) -> np.ndarray:
    image = np.asarray(image, dtype=np.float64)
    return image @ LUMA_WEIGHTS


def gaussian_kernel(sigma: float) -> np.ndarray:
    sigma = float(sigma)
    if sigma <= 1e-9:
        return np.array([1.0], dtype=np.float64)
    radius = max(1, int(np.ceil(3.0 * sigma)))
    coordinates = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(coordinates * coordinates) / (2.0 * sigma * sigma))
    return kernel / kernel.sum()


def _convolve_axis(image: np.ndarray, kernel: np.ndarray, axis: int) -> np.ndarray:
    radius = kernel.size // 2
    pad_width = [(0, 0)] * image.ndim
    pad_width[axis] = (radius, radius)
    padded = np.pad(image, pad_width, mode="reflect" if image.shape[axis] > radius else "edge")
    output = np.zeros_like(image, dtype=np.float64)
    length = image.shape[axis]
    for offset, weight in enumerate(kernel):
        if weight == 0.0:
            continue
        slices = [slice(None)] * image.ndim
        slices[axis] = slice(offset, offset + length)
        output += float(weight) * padded[tuple(slices)]
    return output


def gaussian_blur(image: np.ndarray, sigma: float) -> np.ndarray:
    array = np.asarray(image, dtype=np.float64)
    kernel = gaussian_kernel(sigma)
    if kernel.size == 1:
        return array.copy()
    blurred = _convolve_axis(array, kernel, 0)
    blurred = _convolve_axis(blurred, kernel, 1)
    return blurred


def box_filter(image: np.ndarray, window: int) -> np.ndarray:
    """Edge-replicated rectangular mean filter."""

    window = int(max(1, window))
    if window % 2 == 0:
        window += 1
    kernel = np.full(window, 1.0 / window, dtype=np.float64)
    result = _convolve_axis(np.asarray(image, dtype=np.float64), kernel, 0)
    result = _convolve_axis(result, kernel, 1)
    return result


def gradient_magnitude(gray: np.ndarray) -> np.ndarray:
    gray = np.asarray(gray, dtype=np.float64)
    gy, gx = np.gradient(gray, axis=(0, 1))
    return np.hypot(gx, gy)


def dilate_binary(mask: np.ndarray, radius: int) -> np.ndarray:
    result = np.asarray(mask, dtype=bool).copy()
    for _ in range(max(0, int(radius))):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        expanded = np.zeros_like(result, dtype=bool)
        for dy in range(3):
            for dx in range(3):
                expanded |= padded[dy : dy + result.shape[0], dx : dx + result.shape[1]]
        result = expanded
    return result


def erode_binary(mask: np.ndarray, radius: int) -> np.ndarray:
    inverse = ~np.asarray(mask, dtype=bool)
    return ~dilate_binary(inverse, radius)


def _local_extreme(image: np.ndarray, window: int, reducer) -> np.ndarray:
    image = np.asarray(image, dtype=np.float64)
    window = int(max(1, window))
    if window % 2 == 0:
        window += 1
    radius = window // 2
    padded_y = np.pad(image, ((radius, radius), (0, 0), (0, 0)), mode="edge")
    rows = np.full_like(image, np.inf if reducer == np.minimum else -np.inf)
    for offset in range(window):
        rows = reducer(rows, padded_y[offset : offset + image.shape[0], :, :])
    padded_x = np.pad(rows, ((0, 0), (radius, radius), (0, 0)), mode="edge")
    output = np.full_like(image, np.inf if reducer == np.minimum else -np.inf)
    for offset in range(window):
        output = reducer(output, padded_x[:, offset : offset + image.shape[1], :])
    return output


def local_minimum(image: np.ndarray, window: int) -> np.ndarray:
    return _local_extreme(image, window, np.minimum)


def local_maximum(image: np.ndarray, window: int) -> np.ndarray:
    return _local_extreme(image, window, np.maximum)


def highpass_noise(gray: np.ndarray, sigma: float) -> np.ndarray:
    gray = np.asarray(gray, dtype=np.float64)
    return gray - gaussian_blur(gray, sigma)


def masked_std(values: np.ndarray, mask: np.ndarray) -> float:
    values = np.asarray(values, dtype=np.float64)
    mask = np.asarray(mask, dtype=bool)
    if not np.any(mask):
        return 0.0
    selected = values[mask]
    if float(selected.mean()) != 0.0:
        # The high-pass residual is already zero-mean by construction; removing
        # its finite-sample mean makes the estimate stable on small flat patches.
        selected = selected - selected.mean()
    return float(selected.std(ddof=0))


def masked_mean_gradient(gray: np.ndarray, mask: np.ndarray) -> float:
    gradient = gradient_magnitude(gray)
    mask = np.asarray(mask, dtype=bool)
    if not np.any(mask):
        return 0.0
    return float(gradient[mask].mean())


def ssim_map(reference: np.ndarray, candidate: np.ndarray, window: int = 7) -> np.ndarray:
    """SSIM map on luminance using an edge-replicated uniform local window."""

    x = luminance(np.asarray(reference, dtype=np.float64))
    y = luminance(np.asarray(candidate, dtype=np.float64))
    window = int(max(1, window))
    if window % 2 == 0:
        window += 1
    c1 = 0.01**2
    c2 = 0.03**2
    ux = box_filter(x, window)
    uy = box_filter(y, window)
    uxx = box_filter(x * x, window)
    uyy = box_filter(y * y, window)
    uxy = box_filter(x * y, window)
    vx = np.maximum(uxx - ux * ux, 0.0)
    vy = np.maximum(uyy - uy * uy, 0.0)
    covariance = uxy - ux * uy
    numerator = (2.0 * ux * uy + c1) * (2.0 * covariance + c2)
    denominator = (ux * ux + uy * uy + c1) * (vx + vy + c2)
    return numerator / np.maximum(denominator, 1e-15)


def ssim(reference: np.ndarray, candidate: np.ndarray, window: int = 7) -> float:
    return float(ssim_map(reference, candidate, window).mean())


def psnr(reference: np.ndarray, candidate: np.ndarray) -> float | None:
    reference = np.asarray(reference, dtype=np.float64)
    candidate = np.asarray(candidate, dtype=np.float64)
    mse = float(np.mean((reference - candidate) ** 2))
    if mse <= 0.0:
        return None
    return float(-10.0 * np.log10(mse))


def masked_psnr(
    reference: np.ndarray,
    candidate: np.ndarray,
    mask: np.ndarray,
) -> float | None:
    reference = np.asarray(reference, dtype=np.float64)
    candidate = np.asarray(candidate, dtype=np.float64)
    mask = np.asarray(mask, dtype=bool)
    if not np.any(mask):
        return None
    mse = float(np.mean((reference[mask] - candidate[mask]) ** 2))
    if mse <= 0.0:
        return None
    return float(-10.0 * np.log10(mse))


def masked_rmse(reference: np.ndarray, candidate: np.ndarray, mask: np.ndarray) -> float:
    mask = np.asarray(mask, dtype=bool)
    if not np.any(mask):
        return 0.0
    difference = np.asarray(reference, dtype=np.float64)[mask] - np.asarray(
        candidate, dtype=np.float64
    )[mask]
    return float(np.sqrt(np.mean(difference * difference)))


def masked_mae(reference: np.ndarray, candidate: np.ndarray, mask: np.ndarray) -> float:
    mask = np.asarray(mask, dtype=bool)
    if not np.any(mask):
        return 0.0
    difference = np.asarray(reference, dtype=np.float64)[mask] - np.asarray(
        candidate, dtype=np.float64
    )[mask]
    return float(np.mean(np.abs(difference)))


def detail_scale_from_mask(mask: np.ndarray) -> float:
    """
    Estimate line/stroke thickness using a four-neighbour distance transform.

    The reported scale is twice the median distance-to-background inside the
    annotated detail region, clipped to at least one pixel.
    """

    mask = np.asarray(mask, dtype=bool)
    if not np.any(mask):
        return 1.0
    height, width = mask.shape
    distance = np.full(mask.shape, -1, dtype=np.int32)
    queue: list[tuple[int, int]] = []
    for y in range(height):
        boundary_row = y == 0 or y == height - 1
        for x in range(width):
            if not mask[y, x]:
                continue
            if (
                boundary_row
                or x == 0
                or x == width - 1
                or not mask[y - 1, x]
                or not mask[y + 1, x]
                or not mask[y, x - 1]
                or not mask[y, x + 1]
            ):
                distance[y, x] = 1
                queue.append((y, x))
    head = 0
    while head < len(queue):
        y, x = queue[head]
        head += 1
        next_distance = distance[y, x] + 1
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < height and 0 <= nx < width and mask[ny, nx]:
                if distance[ny, nx] < 0:
                    distance[ny, nx] = next_distance
                    queue.append((ny, nx))
    values = distance[distance > 0].astype(np.float64)
    if values.size == 0:
        return 1.0
    return float(max(1.0, 2.0 * np.median(values)))

