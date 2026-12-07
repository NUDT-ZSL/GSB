"""Small NumPy-only binary mask utilities shared by the implementation."""

from collections import deque
import json
import os
import tempfile

import numpy as np
from PIL import Image


EIGHT_NEIGHBOURS = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def atomic_write_json(path, payload):
    ensure_dir(os.path.dirname(path))
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    fd, temporary = tempfile.mkstemp(
        prefix=".tmp-", suffix=".json", dir=os.path.dirname(path), text=True
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.write("\n")
        os.replace(temporary, path)
    except Exception:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def save_mask_png(path, mask):
    ensure_dir(os.path.dirname(path))
    image = Image.fromarray((np.asarray(mask, dtype=bool) * 255).astype(np.uint8))
    image.save(path)


def load_mask_png(path):
    return np.asarray(Image.open(path).convert("L"), dtype=np.uint8) > 0


def label_components(mask, connectivity=8):
    """Return an int label map and a list of component pixel arrays.

    Components are numbered in deterministic row-major encounter order.
    """

    binary = np.asarray(mask, dtype=bool)
    labels = np.zeros(binary.shape, dtype=np.int32)
    components = []
    if connectivity == 8:
        neighbours = EIGHT_NEIGHBOURS
    else:
        neighbours = ((-1, 0), (0, -1), (0, 1), (1, 0))
    height, width = binary.shape
    next_label = 1
    for y in range(height):
        for x in range(width):
            if not binary[y, x] or labels[y, x] != 0:
                continue
            queue = deque([(y, x)])
            labels[y, x] = next_label
            pixels = []
            while queue:
                cy, cx = queue.popleft()
                pixels.append((cy, cx))
                for dy, dx in neighbours:
                    ny, nx = cy + dy, cx + dx
                    if (
                        0 <= ny < height
                        and 0 <= nx < width
                        and binary[ny, nx]
                        and labels[ny, nx] == 0
                    ):
                        labels[ny, nx] = next_label
                        queue.append((ny, nx))
            components.append(np.asarray(pixels, dtype=np.int32))
            next_label += 1
    return labels, components


def fill_holes(mask):
    """Fill enclosed zero regions of a binary mask."""

    binary = np.asarray(mask, dtype=bool)
    if not binary.any():
        return binary.copy()
    inverse = ~binary
    labels, components = label_components(inverse, connectivity=4)
    outside_labels = set()
    height, width = binary.shape
    for component in components:
        ys = component[:, 0]
        xs = component[:, 1]
        if (
            ys.min() == 0
            or xs.min() == 0
            or ys.max() == height - 1
            or xs.max() == width - 1
        ):
            outside_labels.add(int(labels[ys[0], xs[0]]))
    holes = inverse.copy()
    for label in outside_labels:
        holes[labels == label] = False
    return binary | holes


def binary_erode(mask, radius=1):
    """Erode a binary mask with 8-neighbour passes."""

    result = np.asarray(mask, dtype=bool).copy()
    offsets = (
        (-1, 0),
        (0, -1),
        (0, 1),
        (1, 0),
        (-1, -1),
        (-1, 1),
        (1, -1),
        (1, 1),
    )
    for _ in range(int(radius)):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        eroded = result.copy()
        for dy, dx in offsets:
            eroded &= padded[
                1 + dy : 1 + dy + result.shape[0],
                1 + dx : 1 + dx + result.shape[1],
            ]
        result = eroded
    return result


def binary_dilate(mask, radius=1):
    result = np.asarray(mask, dtype=bool).copy()
    offsets = (
        (-1, 0),
        (0, -1),
        (0, 1),
        (1, 0),
        (-1, -1),
        (-1, 1),
        (1, -1),
        (1, 1),
    )
    for _ in range(int(radius)):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        dilated = np.zeros_like(result)
        for dy, dx in offsets:
            dilated |= padded[
                1 + dy : 1 + dy + result.shape[0],
                1 + dx : 1 + dx + result.shape[1],
            ]
        result = dilated
    return result


def binary_open(mask, radius=1):
    return binary_dilate(binary_erode(mask, radius), radius)


def mask_bbox(mask):
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def mask_area_pixels(mask):
    ys, xs = np.nonzero(mask)
    return sorted((int(y), int(x)) for y, x in zip(ys, xs))


def mask_summary(mask, residual=None):
    ys, xs = np.nonzero(mask)
    area = int(len(ys))
    if area == 0:
        return {
            "area_px": 0,
            "bbox_xyxy": None,
            "centroid_xy": None,
            "mean_residual": 0.0,
            "max_residual": 0.0,
        }
    summary = {
        "area_px": area,
        "bbox_xyxy": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
        "centroid_xy": [round(float(xs.mean()), 4), round(float(ys.mean()), 4)],
        "mean_residual": 0.0,
        "max_residual": 0.0,
    }
    if residual is not None:
        values = np.asarray(residual, dtype=np.float64)[mask]
        summary["mean_residual"] = round(float(values.mean()), 4)
        summary["max_residual"] = round(float(values.max()), 4)
    return summary
