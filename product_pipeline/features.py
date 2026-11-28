"""Corner matching and deterministic robust translation estimation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .imaging import bilinear_sample, gray_float


@dataclass
class FeatureSet:
    points: np.ndarray
    descriptors: np.ndarray
    contrast: np.ndarray


def _box_sum(array: np.ndarray, radius: int) -> np.ndarray:
    padded = np.pad(array, radius, mode="reflect")
    integral = np.pad(padded.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    size = 2 * radius + 1
    return (
        integral[size:, size:]
        - integral[:-size, size:]
        - integral[size:, :-size]
        + integral[:-size, :-size]
    )


def harris_response(gray: np.ndarray, radius: int = 2) -> np.ndarray:
    image = gray_float(gray)
    gx = np.zeros_like(image)
    gy = np.zeros_like(image)
    gx[:, 1:-1] = (image[:, 2:] - image[:, :-2]) * 0.5
    gy[1:-1, :] = (image[2:, :] - image[:-2, :]) * 0.5
    ixx = _box_sum(gx * gx, radius)
    iyy = _box_sum(gy * gy, radius)
    ixy = _box_sum(gx * gy, radius)
    det = ixx * iyy - ixy * ixy
    trace = ixx + iyy
    return det - 0.04 * trace * trace


def _non_max_suppression(
    response: np.ndarray,
    mask: np.ndarray,
    max_points: int,
    min_distance: int = 4,
) -> tuple[np.ndarray, np.ndarray]:
    candidates = np.argwhere(mask & (response > 0))
    if len(candidates) == 0:
        return np.empty((0, 2), dtype=np.float64), np.empty((0,), dtype=np.float64)
    scores = response[candidates[:, 0], candidates[:, 1]]
    order = np.argsort(scores)[::-1]
    selected: list[np.ndarray] = []
    selected_scores: list[float] = []
    radius_sq = min_distance * min_distance
    for pos in order:
        yx = candidates[pos]
        if selected:
            selected_array = np.asarray(selected)
            delta = selected_array - yx
            if np.any(np.sum(delta * delta, axis=1) < radius_sq):
                continue
        selected.append(yx.astype(np.float64))
        selected_scores.append(float(scores[pos]))
        if len(selected) >= max_points:
            break
    points_yx = np.asarray(selected)
    return np.column_stack([points_yx[:, 1], points_yx[:, 0]]), np.asarray(selected_scores)


def detect_features(
    gray: np.ndarray,
    max_points: int = 260,
    roi: tuple[int, int, int, int] | None = None,
    patch_radius: int = 7,
) -> FeatureSet:
    image = gray_float(gray)
    response = harris_response(image)
    height, width = image.shape
    mask = np.zeros_like(image, dtype=bool)
    margin = patch_radius + 2
    if roi is None:
        x0, y0, x1, y1 = margin, margin, width - margin, height - margin
    else:
        x0, y0, x1, y1 = roi
        x0, y0 = max(margin, x0), max(margin, y0)
        x1, y1 = min(width - margin, x1), min(height - margin, y1)
    if x1 <= x0 or y1 <= y0:
        empty = np.empty((0, 2), dtype=np.float64)
        return FeatureSet(empty, np.empty((0, 0)), np.empty((0,)))
    mask[y0:y1, x0:x1] = True
    positive = response[mask]
    if positive.size == 0:
        empty = np.empty((0, 2), dtype=np.float64)
        return FeatureSet(empty, np.empty((0, 0)), np.empty((0,)))
    floor = float(np.percentile(positive, 80)) * 0.08
    mask &= response > floor
    points, _ = _non_max_suppression(response, mask, max_points=max_points)
    descriptors: list[np.ndarray] = []
    contrasts: list[float] = []
    kept: list[np.ndarray] = []
    for x, y in points:
        xi, yi = int(round(x)), int(round(y))
        patch = image[
            yi - patch_radius : yi + patch_radius + 1,
            xi - patch_radius : xi + patch_radius + 1,
        ]
        if patch.shape != (2 * patch_radius + 1, 2 * patch_radius + 1):
            continue
        vector = patch.reshape(-1) - float(patch.mean())
        norm = float(np.linalg.norm(vector))
        contrast = float(patch.std())
        if norm < 1e-6 or contrast < 0.008:
            continue
        descriptors.append(vector / norm)
        contrasts.append(contrast)
        kept.append(np.array([x, y], dtype=np.float64))
    if not kept:
        empty = np.empty((0, 2), dtype=np.float64)
        return FeatureSet(empty, np.empty((0, 0)), np.empty((0,)))
    return FeatureSet(
        np.asarray(kept),
        np.asarray(descriptors, dtype=np.float64),
        np.asarray(contrasts, dtype=np.float64),
    )


def _match_descriptors(
    previous: FeatureSet,
    current: FeatureSet,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if len(previous.points) == 0 or len(current.points) == 0:
        return (
            np.empty((0, 2), dtype=np.float64),
            np.empty((0, 2), dtype=np.float64),
            np.empty((0,), dtype=np.float64),
        )
    similarity = current.descriptors @ previous.descriptors.T
    distance = np.maximum(0.0, 2.0 - 2.0 * similarity)
    best = np.argmin(distance, axis=1)
    best_distance = distance[np.arange(len(best)), best]
    if distance.shape[1] > 1:
        sorted_distance = np.partition(distance, 1, axis=1)[:, :2]
        second_distance = sorted_distance[:, 1]
        ratio = best_distance / np.maximum(second_distance, 1e-9)
    else:
        ratio = np.full_like(best_distance, 0.0)
    reverse = np.argmin(distance, axis=0)
    mutual = reverse[best] == np.arange(len(best))
    accepted = mutual & (best_distance < 0.105) & (ratio < 0.88)
    current_points = current.points[accepted]
    previous_points = previous.points[best[accepted]]
    quality = 1.0 - best_distance[accepted] / 0.105
    return current_points, previous_points, np.clip(quality, 0.0, 1.0)


def _phase_correlation(
    previous: np.ndarray,
    current: np.ndarray,
    max_shift: int = 12,
) -> tuple[float, float, float]:
    a = gray_float(previous)
    b = gray_float(current)
    height, width = a.shape
    window = np.outer(np.hanning(height), np.hanning(width))
    a = (a - float(a.mean())) * window
    b = (b - float(b.mean())) * window
    cross = np.fft.fft2(a) * np.conj(np.fft.fft2(b))
    cross /= np.maximum(np.abs(cross), 1e-9)
    corr = np.fft.ifft2(cross).real
    corr = np.fft.fftshift(corr)
    center_y, center_x = height // 2, width // 2
    region = corr[
        center_y - max_shift : center_y + max_shift + 1,
        center_x - max_shift : center_x + max_shift + 1,
    ]
    peak_y, peak_x = np.unravel_index(int(np.argmax(region)), region.shape)
    shift_y = peak_y - max_shift
    shift_x = peak_x - max_shift
    peak = float(region[peak_y, peak_x])
    # The inverse FFT peak gives current-minus-previous; matching uses previous-current.
    return -float(shift_x), -float(shift_y), peak / max(float(corr.mean()), 1e-9)


def _refine_translation(
    previous: np.ndarray,
    current: np.ndarray,
    dx: float,
    dy: float,
    roi: tuple[int, int, int, int] | None,
) -> tuple[float, float]:
    """Sub-pixel Gauss-Newton refinement using the surrounding product texture."""

    prev = gray_float(previous)
    curr = gray_float(current)
    height, width = prev.shape
    if roi is None:
        x0, y0, x1, y1 = 10, 10, width - 10, height - 10
    else:
        x0, y0, x1, y1 = roi
    x0, y0 = max(8, x0), max(8, y0)
    x1, y1 = min(width - 8, x1), min(height - 8, y1)
    if x1 <= x0 + 8 or y1 <= y0 + 8:
        return dx, dy
    yy, xx = np.indices((height, width), dtype=np.float64)
    valid = np.zeros((height, width), dtype=bool)
    valid[y0:y1, x0:x1] = True
    for _ in range(8):
        warped = bilinear_sample(curr, xx - dx, yy - dy)
        sample_valid = (
            valid
            & (xx - dx >= 1)
            & (xx - dx < width - 1)
            & (yy - dy >= 1)
            & (yy - dy < height - 1)
        )
        if sample_valid.sum() < 100:
            break
        gx = np.zeros_like(warped)
        gy = np.zeros_like(warped)
        gx[:, 1:-1] = (warped[:, 2:] - warped[:, :-2]) * 0.5
        gy[1:-1, :] = (warped[2:, :] - warped[:-2, :]) * 0.5
        residual = prev - warped
        sx = gx[sample_valid]
        sy = gy[sample_valid]
        r = residual[sample_valid]
        hxx = float(np.dot(sx, sx))
        hyy = float(np.dot(sy, sy))
        hxy = float(np.dot(sx, sy))
        bx = float(np.dot(sx, r))
        by = float(np.dot(sy, r))
        det = hxx * hyy - hxy * hxy
        if det < 1e-7:
            break
        delta_x = -(hyy * bx - hxy * by) / det
        delta_y = -(hxx * by - hxy * bx) / det
        delta_x = float(np.clip(delta_x, -0.75, 0.75))
        delta_y = float(np.clip(delta_y, -0.75, 0.75))
        dx += delta_x
        dy += delta_y
        if abs(delta_x) < 0.005 and abs(delta_y) < 0.005:
            break
    return dx, dy


def estimate_translation(
    previous: np.ndarray,
    current: np.ndarray,
    roi: tuple[int, int, int, int] | None = None,
    max_points: int = 260,
    prior: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Estimate the current frame position relative to the previous frame."""

    previous_features = detect_features(previous, max_points=max_points, roi=roi)
    current_features = detect_features(current, max_points=max_points, roi=roi)
    curr_pts, prev_pts, quality = _match_descriptors(previous_features, current_features)
    matches = [
        {
            "current": [float(x), float(y)],
            "previous": [float(px), float(py)],
            "quality": float(q),
        }
        for (x, y), (px, py), q in zip(curr_pts, prev_pts, quality)
    ]
    fallback_reason: str | None = None
    inlier_mask = np.zeros(len(matches), dtype=bool)
    dx = dy = 0.0
    confidence = 0.0
    if len(matches) >= 8:
        shifts = prev_pts - curr_pts
        rng = np.random.default_rng(271828)
        best_mask = np.zeros(len(shifts), dtype=bool)
        best_count = -1
        best_error = np.inf
        threshold = 1.35
        for _ in range(180):
            sample = rng.choice(len(shifts), size=2, replace=False)
            if np.linalg.norm(shifts[sample[0]] - shifts[sample[1]]) > 2.0:
                continue
            candidate = shifts[sample].mean(axis=0)
            residual = np.linalg.norm(shifts - candidate, axis=1)
            mask = residual < threshold
            count = int(mask.sum())
            error = float(residual[mask].mean()) if count else np.inf
            if count > best_count or (count == best_count and error < best_error):
                best_count = count
                best_error = error
                best_mask = mask
        if best_count >= 6:
            inlier_mask = best_mask
            y_center = float(curr_pts[:, 1].mean())
            rel_y = (curr_pts[:, 1] + prev_pts[:, 1]) * 0.5 - y_center
            design = np.column_stack([np.ones(len(rel_y)), rel_y])
            weights = np.sqrt(quality[inlier_mask])
            for _ in range(2):
                weighted_design = design[inlier_mask] * weights[:, None]
                coeff_x = np.linalg.lstsq(
                    weighted_design, shifts[inlier_mask, 0] * weights, rcond=None
                )[0]
                coeff_y = np.linalg.lstsq(
                    weighted_design, shifts[inlier_mask, 1] * weights, rcond=None
                )[0]
                residual_x = shifts[:, 0] - design @ coeff_x
                residual_y = shifts[:, 1] - design @ coeff_y
                new_mask = np.hypot(residual_x, residual_y) < threshold
                if new_mask.sum() < 6:
                    break
                inlier_mask = new_mask
                weights = np.sqrt(quality[inlier_mask])
            dx = float(coeff_x[0])
            dy = float(coeff_y[0])
            inlier_ratio = float(inlier_mask.mean())
            confidence = min(1.0, best_count / 14.0) * (0.55 + 0.45 * inlier_ratio)
            fallback_reason = None if best_count >= 10 else "sparse_feature_matches"
        else:
            fallback_reason = "insufficient_feature_matches"
    else:
        fallback_reason = "insufficient_feature_matches"

    low_confidence = fallback_reason is not None or confidence < 0.42
    if fallback_reason is not None:
        phase_dx, phase_dy, peak_score = _phase_correlation(previous, current)
        if peak_score > 2.2 and (abs(phase_dx) + abs(phase_dy)) > 0.03:
            dx, dy = phase_dx, phase_dy
            confidence = float(np.clip(0.12 + 0.08 * peak_score, 0.12, 0.40))
            fallback_reason += "+phase_correlation"
        elif prior is not None:
            dx, dy = float(prior[0]), float(prior[1])
            confidence = 0.10
            fallback_reason += "+prior_velocity"
        else:
            # Never silently reuse zero displacement.
            dx, dy, _ = _phase_correlation(previous, current)
            confidence = 0.08
            fallback_reason += "+phase_peak"
        low_confidence = True

    if len(matches) >= 8:
        dx, dy = _refine_translation(previous, current, dx, dy, roi)

    return {
        "dx": float(dx),
        "dy": float(dy),
        "confidence": float(np.clip(confidence, 0.0, 1.0)),
        "low_confidence": bool(low_confidence),
        "fallback_reason": fallback_reason,
        "feature_count_previous": int(len(previous_features.points)),
        "feature_count_current": int(len(current_features.points)),
        "match_count": int(len(matches)),
        "inlier_count": int(inlier_mask.sum()),
        "match_points": matches,
        "inlier_flags": inlier_mask.astype(int).tolist(),
    }


def affine_shift_apply(
    image: np.ndarray,
    dx: float,
    dy: float,
    fill: float = 0.0,
) -> np.ndarray:
    height, width = image.shape[:2]
    yy, xx = np.indices((height, width), dtype=np.float64)
    return bilinear_sample(image, xx - dx, yy - dy, fill=fill)
