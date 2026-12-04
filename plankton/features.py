"""Harris corner detection, patch descriptors and NN-ratio matching.

Pure NumPy + Pillow implementation; no OpenCV dependency.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter


@dataclass
class Keypoint:
    frame_id: int
    uv: np.ndarray
    response: float
    descriptor: np.ndarray


@dataclass
class Match:
    index0: int
    index1: int
    uv0: np.ndarray
    uv1: np.ndarray
    distance: float
    ratio: float


def load_gray(path: str) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"), dtype=np.float64)


def _box_filter(img: np.ndarray, radius: int) -> np.ndarray:
    padded = np.pad(img, radius, mode="edge")
    integral = np.pad(padded, ((1, 0), (1, 0)), mode="constant").cumsum(0).cumsum(1)
    size = 2 * radius + 1
    total = (
        integral[size:, size:]
        - integral[:-size, size:]
        - integral[size:, :-size]
        + integral[:-size, :-size]
    )
    return total / (size * size)


def harris_keypoints(gray: np.ndarray, frame_id: int, cfg: dict) -> list[Keypoint]:
    k = cfg["harris_k"]
    nms_radius = cfg["nms_radius"]
    desc_radius = cfg["descriptor_radius"]
    max_kps = cfg["max_keypoints"]

    # Sobel gradients.
    gx = np.zeros_like(gray)
    gy = np.zeros_like(gray)
    gx[:, 1:-1] = (gray[:, 2:] - gray[:, :-2]) * 0.5
    gy[1:-1, :] = (gray[2:, :] - gray[:-2, :]) * 0.5

    ixx = _box_filter(gx * gx, 2)
    iyy = _box_filter(gy * gy, 2)
    ixy = _box_filter(gx * gy, 2)
    response = (ixx * iyy - ixy * ixy) - k * (ixx + iyy) ** 2

    # Non-maximum suppression via Pillow max filter.
    response_img = Image.fromarray(response.astype(np.float32), mode="F")
    local_max = np.asarray(response_img.filter(ImageFilter.MaxFilter(size=2 * nms_radius + 1)))
    positive = response > 0.0
    is_max = np.isclose(response, local_max) & positive
    threshold = np.quantile(response[positive], 0.82) if np.any(positive) else np.inf
    ys, xs = np.where(is_max & (response >= threshold))

    # Keep descriptors fully inside the image.
    h, w = gray.shape
    valid = (
        (xs >= desc_radius + 1)
        & (xs < w - desc_radius - 1)
        & (ys >= desc_radius + 1)
        & (ys < h - desc_radius - 1)
    )
    xs, ys = xs[valid], ys[valid]
    if xs.size == 0:
        return []
    scores = response[ys, xs]
    order = np.argsort(scores)[::-1][:max_kps]

    keypoints = []
    patch_size = 2 * desc_radius + 1
    for idx in order:
        x, y = int(xs[idx]), int(ys[idx])
        patch = gray[y - desc_radius : y + desc_radius + 1,
                     x - desc_radius : x + desc_radius + 1].copy()
        # Joint intensity + gradient descriptor: gradients distinguish
        # structures that share similar mean intensity (overlapping bodies).
        gx_patch = np.zeros_like(patch)
        gy_patch = np.zeros_like(patch)
        gx_patch[:, 1:-1] = (patch[:, 2:] - patch[:, :-2]) * 0.5
        gy_patch[1:-1, :] = (patch[2:, :] - patch[:-2, :]) * 0.5
        intensity = patch - patch.mean()
        combined = np.concatenate([
            intensity.ravel(), gx_patch.ravel(), gy_patch.ravel()
        ])
        norm = np.linalg.norm(combined)
        descriptor = combined / norm if norm > 1e-9 else np.zeros_like(combined)
        keypoints.append(
            Keypoint(
                frame_id=frame_id,
                uv=np.array([x, y], dtype=np.float64),
                response=float(scores[idx]),
                descriptor=descriptor,
            )
        )
    return keypoints


def _descriptor_matrix(keypoints: list[Keypoint]) -> np.ndarray:
    if not keypoints:
        return np.empty((0, 1))
    return np.vstack([kp.descriptor for kp in keypoints])


def ratio_match(kps0: list[Keypoint], kps1: list[Keypoint], cfg: dict) -> list[Match]:
    ratio_threshold = cfg["ratio_threshold"]
    cross_check = cfg.get("cross_check", True)
    if not kps0 or not kps1:
        return []
    d0 = _descriptor_matrix(kps0)
    d1 = _descriptor_matrix(kps1)
    # Squared Euclidean distances (NCC patches => monotone with Euclidean).
    distances_sq = (
        np.sum(d0 * d0, axis=1)[:, None]
        + np.sum(d1 * d1, axis=1)[None, :]
        - 2.0 * d0 @ d1.T
    )
    distances_sq = np.maximum(distances_sq, 0.0)
    distances = np.sqrt(distances_sq)

    def nearest_pairs(mat: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        order = np.argsort(mat, axis=1)
        best = order[:, 0]
        second = order[:, 1]
        rows = np.arange(mat.shape[0])
        best_d = mat[rows, best]
        second_d = mat[rows, second]
        ratios = np.where(second_d > 1e-12, best_d / np.maximum(second_d, 1e-12), 0.0)
        return best, best_d, ratios

    best_1, best_d1, ratios = nearest_pairs(distances)
    forward = dict()
    for i in range(d0.shape[0]):
        if ratios[i] <= ratio_threshold:
            forward[i] = int(best_1[i])

    if cross_check:
        best_0, _, _ = nearest_pairs(distances.T)
        backward = {int(j): int(best_0[j]) for j in range(d1.shape[0])}
        forward = {i: j for i, j in forward.items() if backward.get(j) == i}

    matches = []
    for i, j in forward.items():
        matches.append(
            Match(
                index0=i,
                index1=j,
                uv0=kps0[i].uv.copy(),
                uv1=kps1[j].uv.copy(),
                distance=float(best_d1[i]),
                ratio=float(ratios[i]),
            )
        )
    return matches


def match_quality_report(matches: list[Match], ratio_threshold: float) -> dict:
    if not matches:
        return {
            "ratio_threshold": ratio_threshold,
            "num_matches": 0,
            "mean_descriptor_distance": None,
            "median_descriptor_distance": None,
            "mean_ratio": None,
            "median_ratio": None,
        }
    distances = np.array([m.distance for m in matches])
    ratios = np.array([m.ratio for m in matches])
    return {
        "ratio_threshold": ratio_threshold,
        "num_matches": len(matches),
        "mean_descriptor_distance": float(distances.mean()),
        "median_descriptor_distance": float(np.median(distances)),
        "mean_ratio": float(ratios.mean()),
        "median_ratio": float(np.median(ratios)),
    }
