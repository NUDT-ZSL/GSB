"""Small NumPy/Pillow image operations used by the offline pipeline."""

from __future__ import annotations

import numpy as np


def rgb_to_gray(image: np.ndarray) -> np.ndarray:
    image = np.asarray(image, dtype=np.float32)
    return (
        image[..., 0] * 0.299
        + image[..., 1] * 0.587
        + image[..., 2] * 0.114
    )


def rgb_to_hsv(image: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rgb = np.asarray(image, dtype=np.float32) / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    maximum = rgb.max(axis=2)
    minimum = rgb.min(axis=2)
    delta = maximum - minimum
    saturation = np.divide(delta, maximum, out=np.zeros_like(delta), where=maximum > 0)

    hue = np.zeros_like(maximum)
    nonzero = delta > 1e-7
    red = nonzero & (maximum == r)
    green = nonzero & (maximum == g) & ~red
    blue = nonzero & (maximum == b) & ~red & ~green
    hue[red] = ((g[red] - b[red]) / delta[red]) % 6
    hue[green] = (b[green] - r[green]) / delta[green] + 2
    hue[blue] = (r[blue] - g[blue]) / delta[blue] + 4
    hue = hue / 6.0
    return hue, saturation, maximum


def binary_open(mask: np.ndarray, kernel: int = 3) -> np.ndarray:
    if kernel <= 1:
        return mask.astype(bool)
    radius = kernel // 2
    padded = np.pad(mask.astype(np.uint8), radius, constant_values=0)
    integral = padded.cumsum(axis=0).cumsum(axis=1)
    integral = np.pad(integral, ((1, 0), (1, 0)), constant_values=0)
    height, width = mask.shape
    total = (
        integral[kernel:, kernel:]
        - integral[:-kernel, kernel:]
        - integral[kernel:, :-kernel]
        + integral[:-kernel, :-kernel]
    )
    return total > (kernel * kernel // 2) if height and width else np.zeros_like(mask)


def binary_close(mask: np.ndarray, kernel: int = 3) -> np.ndarray:
    return ~binary_open(~mask.astype(bool), kernel)


def erode(mask: np.ndarray, kernel: int = 3) -> np.ndarray:
    if kernel <= 1:
        return mask.astype(bool)
    radius = kernel // 2
    padded = np.pad(mask.astype(np.uint8), radius, constant_values=0)
    integral = padded.cumsum(axis=0).cumsum(axis=1)
    integral = np.pad(integral, ((1, 0), (1, 0)), constant_values=0)
    height, width = mask.shape
    total = (
        integral[kernel:, kernel:]
        - integral[:-kernel, kernel:]
        - integral[kernel:, :-kernel]
        + integral[:-kernel, :-kernel]
    )
    return total == kernel * kernel if height and width else np.zeros_like(mask)


def connected_components(mask: np.ndarray) -> list[np.ndarray]:
    """Return a list of boolean component masks without external dependencies."""

    mask = np.asarray(mask, dtype=bool)
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components: list[np.ndarray] = []
    for start_y, start_x in zip(*np.nonzero(mask)):
        if visited[start_y, start_x]:
            continue
        component = np.zeros_like(mask, dtype=bool)
        stack = [(int(start_y), int(start_x))]
        visited[start_y, start_x] = True
        while stack:
            y, x = stack.pop()
            component[y, x] = True
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < height and 0 <= nx < width:
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
        components.append(component)
    return components


def remove_small_components(mask: np.ndarray, min_pixels: int) -> np.ndarray:
    if min_pixels <= 1:
        return mask.astype(bool)
    cleaned = np.zeros_like(mask, dtype=bool)
    for component in connected_components(mask):
        if int(component.sum()) >= min_pixels:
            cleaned |= component
    return cleaned


def dilate(mask: np.ndarray, kernel: int = 3) -> np.ndarray:
    if kernel <= 1:
        return mask.astype(bool)
    radius = kernel // 2
    padded = np.pad(mask.astype(np.uint8), radius, constant_values=0)
    integral = padded.cumsum(axis=0).cumsum(axis=1)
    integral = np.pad(integral, ((1, 0), (1, 0)), constant_values=0)
    height, width = mask.shape
    total = (
        integral[kernel:, kernel:]
        - integral[:-kernel, kernel:]
        - integral[kernel:, :-kernel]
        + integral[:-kernel, :-kernel]
    )
    return total > 0 if height and width else np.zeros_like(mask)


def bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    rows, columns = np.nonzero(mask)
    if rows.size == 0:
        return None
    return (
        int(columns.min()),
        int(rows.min()),
        int(columns.max() - columns.min() + 1),
        int(rows.max() - rows.min() + 1),
    )


def fill_holes(mask: np.ndarray) -> np.ndarray:
    mask = np.asarray(mask, dtype=bool)
    height, width = mask.shape
    background = ~mask
    visited = np.zeros_like(mask, dtype=bool)
    stack: list[tuple[int, int]] = []
    for x in range(width):
        for y in (0, height - 1):
            if background[y, x] and not visited[y, x]:
                visited[y, x] = True
                stack.append((y, x))
    for y in range(height):
        for x in (0, width - 1):
            if background[y, x] and not visited[y, x]:
                visited[y, x] = True
                stack.append((y, x))
    while stack:
        y, x = stack.pop()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < height and 0 <= nx < width:
                if background[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    stack.append((ny, nx))
    holes = background & ~visited
    return mask | holes


def box_blur(image: np.ndarray, kernel: int = 5) -> np.ndarray:
    if kernel <= 1:
        return image.astype(np.float32)
    radius = kernel // 2
    padded = np.pad(image.astype(np.float32), radius, mode="edge")
    integral = padded.cumsum(axis=0).cumsum(axis=1)
    integral = np.pad(integral, ((1, 0), (1, 0)), constant_values=0)
    height, width = image.shape
    total = (
        integral[kernel:, kernel:]
        - integral[:-kernel, kernel:]
        - integral[kernel:, :-kernel]
        + integral[:-kernel, :-kernel]
    )
    return total / (kernel * kernel)
