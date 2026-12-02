"""Reference-line and fiducial detection on corrected grayscale frames."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def _box_blur(image: np.ndarray, radius: int) -> np.ndarray:
    arr = np.asarray(image, dtype=np.float64)
    padded = np.pad(arr, radius, mode="edge")
    integral = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    integral = np.pad(integral, ((1, 0), (1, 0)))
    k = 2 * radius + 1
    summed = (
        integral[k:, k:]
        - integral[:-k, k:]
        - integral[k:, :-k]
        + integral[:-k, :-k]
    )
    return summed / float(k * k)


def _fit_line_tls(x: np.ndarray, y: np.ndarray) -> tuple[float, float, np.ndarray]:
    """Total least squares line fit returning slope, intercept, residuals."""

    cx = float(np.mean(x))
    cy = float(np.mean(y))
    centered = np.column_stack((x - cx, y - cy))
    covariance = centered.T @ centered
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    normal = eigenvectors[:, int(np.argmin(eigenvalues))]
    nx, ny = float(normal[0]), float(normal[1])
    if abs(ny) < 1e-9:
        slope = float("inf")
        intercept = float("nan")
    else:
        slope = -nx / ny
        intercept = cy - slope * cx
    residuals = nx * (x - cx) + ny * (y - cy)
    return slope, intercept, residuals


def _refine_line_ridge(
    image: np.ndarray,
    valid_mask: np.ndarray,
    glare_mask: np.ndarray,
    slope: float,
    intercept: float,
    *,
    search_radius: int = 7,
) -> dict[str, Any]:
    """Refine a Hough line onto the bright ridge centre."""

    height, width = image.shape
    xs = np.arange(8, width - 8, 3, dtype=np.float64)
    samples_x: list[float] = []
    samples_y: list[float] = []
    strengths: list[float] = []
    for x in xs:
        y_center = slope * x + intercept
        y0 = int(round(y_center))
        if y0 - search_radius < 0 or y0 + search_radius >= height:
            continue
        xi = int(x)
        if not valid_mask[y0, xi] or glare_mask[y0, xi] > 0:
            continue
        column = image[y0 - search_radius : y0 + search_radius + 1, xi].astype(np.float64)
        local_valid = (valid_mask[y0 - search_radius : y0 + search_radius + 1, xi] > 0) & (
            glare_mask[y0 - search_radius : y0 + search_radius + 1, xi] == 0
        )
        if np.count_nonzero(local_valid) < search_radius:
            continue
        masked = np.where(local_valid, column, -np.inf)
        local = int(np.argmax(masked))
        peak = float(masked[local])
        local_min = float(np.min(column[local_valid]))
        if peak - local_min < 24.0 or peak < 95.0:
            continue
        samples_x.append(float(x))
        samples_y.append(float(y0 - search_radius + local))
        strengths.append(peak - local_min)

    if len(samples_x) < 20:
        return {
            "ok": False,
            "reason": "reference line ridge has too few visible samples",
            "inliers": 0,
            "line_slope": slope,
            "line_intercept": intercept,
        }

    x_arr = np.asarray(samples_x, dtype=np.float64)
    y_arr = np.asarray(samples_y, dtype=np.float64)
    fit_slope, fit_intercept, residuals = _fit_line_tls(x_arr, y_arr)
    if not np.isfinite(fit_slope):
        fit_slope, fit_intercept = slope, intercept
        residuals = y_arr - (fit_slope * x_arr + fit_intercept)
    keep = np.ones_like(x_arr, dtype=bool)
    for _ in range(3):
        fit_slope, fit_intercept, residuals = _fit_line_tls(x_arr[keep], y_arr[keep])
        new_keep = np.abs(residuals) <= 2.4
        if np.count_nonzero(new_keep) < 16:
            break
        if np.array_equal(new_keep, keep):
            keep = new_keep
            break
        # Recompute residuals for all retained samples against this fit.
        all_residuals = y_arr - (fit_slope * x_arr + fit_intercept)
        keep = np.abs(all_residuals) <= 2.6

    if np.count_nonzero(keep) < 16:
        return {
            "ok": False,
            "reason": "reference line ridge refinement failed",
            "inliers": int(np.count_nonzero(keep)),
            "line_slope": slope,
            "line_intercept": intercept,
        }

    inlier_x = x_arr[keep]
    inlier_y = y_arr[keep]
    final_slope, final_intercept, final_residuals = _fit_line_tls(inlier_x, inlier_y)
    return {
        "ok": True,
        "line_slope": float(final_slope),
        "line_intercept": float(final_intercept),
        "inliers": int(len(inlier_x)),
        "rms_residual_px": float(np.sqrt(np.mean(final_residuals**2))),
        "samples": int(len(x_arr)),
        "ridge_strength_mean": float(np.mean(strengths)) if strengths else 0.0,
    }


def detect_reference_line(
    image: np.ndarray,
    valid_mask: np.ndarray | None,
    glare_mask: np.ndarray | None,
    *,
    angle_min_deg: float = 60.0,
    angle_max_deg: float = 120.0,
    angle_step_deg: float = 0.15,
    edge_percentile: float = 95.5,
) -> dict[str, Any]:
    """Detect the tilted horizon/reference line with a constrained Hough transform."""

    img = np.asarray(image, dtype=np.float64)
    height, width = img.shape
    gy, gx = np.gradient(img)
    gradient = np.hypot(gx, gy)
    valid = np.ones((height, width), dtype=bool)
    if valid_mask is not None:
        valid &= np.asarray(valid_mask) > 0
    if glare_mask is not None:
        valid &= np.asarray(glare_mask) == 0
    # Avoid the black out-of-domain border introduced by lens correction.
    valid[:3, :] = False
    valid[-3:, :] = False
    valid[:, :3] = False
    valid[:, -3:] = False
    if not np.any(valid):
        return {
            "ok": False,
            "code": "E_TRACK_LINE",
            "reason": "no valid pixels for reference-line detection",
        }

    threshold = float(np.percentile(gradient[valid], edge_percentile))
    threshold = max(threshold, 18.0)
    edge_mask = (gradient >= threshold) & valid
    if np.count_nonzero(edge_mask) < 100:
        return {
            "ok": False,
            "code": "E_TRACK_LINE",
            "reason": "insufficient gradient support for reference line",
            "edge_pixels": int(np.count_nonzero(edge_mask)),
        }
    ys, xs = np.nonzero(edge_mask)

    angles = np.radians(np.arange(angle_min_deg, angle_max_deg + 1e-9, angle_step_deg))
    rho_min = -height - 8
    rho_max = width + 8
    rho_bins = np.arange(rho_min, rho_max + 1.0, 1.0)
    best_theta = math.pi / 2
    best_rho = 0.0
    best_count = -1
    # Evaluate all candidate normal angles.  This is deliberately constrained
    # to the plausible horizon range, preventing buoy edges from dominating.
    for theta in angles:
        cos_t = float(math.cos(theta))
        sin_t = float(math.sin(theta))
        rho = xs * cos_t + ys * sin_t
        indices = np.rint(rho - rho_min).astype(np.int64)
        histogram = np.bincount(indices, minlength=len(rho_bins))
        peak_index = int(np.argmax(histogram))
        peak_count = int(histogram[peak_index])
        if peak_count > best_count:
            best_count = peak_count
            best_theta = float(theta)
            best_rho = float(rho_min + peak_index)

    sin_t = math.sin(best_theta)
    cos_t = math.cos(best_theta)
    if abs(sin_t) < 1e-8:
        return {"ok": False, "code": "E_TRACK_LINE", "reason": "degenerate Hough angle"}
    hough_slope = -cos_t / sin_t
    hough_intercept = best_rho / sin_t
    ridge = _refine_line_ridge(img, valid, np.zeros_like(valid, dtype=np.uint8) if glare_mask is None else glare_mask, hough_slope, hough_intercept)
    if not ridge["ok"]:
        return {
            "ok": False,
            "code": "E_TRACK_LINE",
            "reason": ridge["reason"],
            "hough": {
                "angle_deg": float(math.degrees(best_theta) - 90.0),
                "slope": float(hough_slope),
                "intercept": float(hough_intercept),
                "edge_support": best_count,
            },
            "inliers": ridge.get("inliers", 0),
        }

    slope = float(ridge["line_slope"])
    intercept = float(ridge["line_intercept"])
    return {
        "ok": True,
        "code": None,
        "method": "constrained_hough_plus_bright_ridge_tls",
        "line_slope": slope,
        "line_intercept": intercept,
        "roll_deg": float(math.degrees(math.atan(slope))),
        "line_y_at_body_x": float(slope * 320.0 + intercept),
        "inliers": int(ridge["inliers"]),
        "rms_residual_px": float(ridge["rms_residual_px"]),
        "samples": int(ridge["samples"]),
        "edge_support": int(best_count),
        "ridge_strength_mean": float(ridge["ridge_strength_mean"]),
    }


def _components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    result: list[list[tuple[int, int]]] = []
    ys, xs = np.nonzero(mask)
    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if visited[start_y, start_x]:
            continue
        visited[start_y, start_x] = True
        stack = [(start_y, start_x)]
        pixels: list[tuple[int, int]] = []
        while stack:
            y, x = stack.pop()
            pixels.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny = y + dy
                    nx = x + dx
                    if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
        result.append(pixels)
    return result


def detect_fiducial_candidates(
    image: np.ndarray,
    valid_mask: np.ndarray | None,
    glare_mask: np.ndarray | None,
    *,
    highpass_threshold: float = 30.0,
    background_radius: int = 5,
    min_area: int = 10,
    max_area: int = 260,
    max_candidates: int = 12,
    min_fill: float = 0.32,
    max_aspect: float = 1.75,
) -> dict[str, Any]:
    """Extract round, locally bright fiducial candidates."""

    img = np.asarray(image, dtype=np.uint8)
    background = _box_blur(img, background_radius)
    highpass = img.astype(np.float64) - background
    valid = np.ones_like(img, dtype=bool)
    if valid_mask is not None:
        valid &= np.asarray(valid_mask) > 0
    if glare_mask is not None:
        valid &= np.asarray(glare_mask) == 0
    valid[:3, :] = False
    valid[-3:, :] = False
    valid[:, :3] = False
    valid[:, -3:] = False
    binary = (highpass > highpass_threshold) & valid
    component_pixels = _components(binary)

    candidates: list[dict[str, Any]] = []
    for pixels in component_pixels:
        area = len(pixels)
        if area < min_area or area > max_area:
            continue
        ys = np.asarray([p[0] for p in pixels], dtype=np.float64)
        xs = np.asarray([p[1] for p in pixels], dtype=np.float64)
        bbox_w = int(xs.max() - xs.min() + 1)
        bbox_h = int(ys.max() - ys.min() + 1)
        if max(bbox_w, bbox_h) > 30 or min(bbox_w, bbox_h) < 2:
            continue
        aspect = max(bbox_w, bbox_h) / max(1.0, min(bbox_w, bbox_h))
        fill = area / float(bbox_w * bbox_h)
        if aspect > max_aspect or fill < min_fill:
            continue
        weights = np.maximum(highpass[ys.astype(int), xs.astype(int)], 0.0)
        weight_sum = float(np.sum(weights))
        if weight_sum <= 1e-9:
            continue
        cx = float(np.sum(xs * weights) / weight_sum)
        cy = float(np.sum(ys * weights) / weight_sum)
        peak = float(np.max(highpass[ys.astype(int), xs.astype(int)]))
        circularity = min(aspect, 2.0) / max(fill, 0.05)
        score = area * fill + 0.55 * peak - 1.6 * max(0.0, circularity - 1.7)
        candidates.append(
            {
                "x": _round(cx, 4),
                "y": _round(cy, 4),
                "area": int(area),
                "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
                "bbox_width": bbox_w,
                "bbox_height": bbox_h,
                "aspect": _round(aspect, 4),
                "fill": _round(fill, 4),
                "peak_contrast": _round(peak, 3),
                "score": _round(score, 4),
            }
        )

    candidates.sort(key=lambda c: (c["score"], c["area"]), reverse=True)
    candidates = candidates[:max_candidates]
    return {
        "ok": bool(candidates),
        "candidates": candidates,
        "component_count": len(component_pixels),
        "threshold": highpass_threshold,
        "valid_pixel_fraction": _round(float(np.mean(valid)), 6),
    }


def _round(value: float, digits: int = 6) -> float:
    return float(round(float(value), digits))


def _similarity_fit(source: np.ndarray, dest: np.ndarray) -> tuple[float, np.ndarray, float]:
    """Fit dest ~= R(theta) * source + t and return theta, t, RMS."""

    source_center = np.mean(source, axis=0)
    dest_center = np.mean(dest, axis=0)
    xs = source[:, 0] - source_center[0]
    ys = source[:, 1] - source_center[1]
    xd = dest[:, 0] - dest_center[0]
    yd = dest[:, 1] - dest_center[1]
    cos_part = float(np.sum(xs * xd + ys * yd))
    sin_part = float(np.sum(xs * yd - ys * xd))
    theta = math.atan2(sin_part, cos_part)
    c = math.cos(theta)
    s = math.sin(theta)
    rotation = np.array([[c, -s], [s, c]], dtype=np.float64)
    transformed = source @ rotation.T
    residual_vectors = dest - (transformed + dest_center - source_center @ rotation.T)
    rms = float(np.sqrt(np.mean(np.sum(residual_vectors**2, axis=1))))
    translation = dest_center - source_center @ rotation.T
    return theta, translation, rms


def _permutations(items: list[int], length: int) -> list[tuple[int, ...]]:
    if length == 0:
        return [()]
    result: list[tuple[int, ...]] = []
    for index, item in enumerate(items):
        remaining = items[:index] + items[index + 1 :]
        for tail in _permutations(remaining, length - 1):
            result.append((item,) + tail)
    return result


def match_fiducials(
    candidates: list[dict[str, Any]],
    layout: list[dict[str, Any]],
    *,
    min_matched_points: int = 4,
    max_match_rms_px: float = 2.2,
) -> dict[str, Any]:
    """Associate detected blobs with the known asymmetric fiducial layout.

    Candidate subsets and ID permutations are tested under a rigid similarity
    transform (rotation + translation).  The fitted rotation is the observed
    buoy image axis; translation is the observed body centre.
    """

    if len(candidates) < min_matched_points:
        return {
            "ok": False,
            "reason_code": "E_TRACK_INSUFFICIENT",
            "reason": f"检测到 {len(candidates)} 个候选，少于最少匹配点数 {min_matched_points}",
            "matched": [],
            "matched_count": len(candidates),
        }

    layout_xy = np.asarray([[item["dx"], item["dy"]] for item in layout], dtype=np.float64)
    candidate_xy = np.asarray([[item["x"], item["y"]] for item in candidates], dtype=np.float64)
    candidate_objects = candidates[: min(len(candidates), 10)]
    candidate_xy = candidate_xy[: len(candidate_objects)]
    best: dict[str, Any] | None = None
    best_rms = float("inf")
    best_by_k: dict[int, tuple[dict[str, Any], float]] = {}

    max_k = min(len(candidate_objects), len(layout_xy))
    for k in range(max_k, min_matched_points - 1, -1):
        # Enumerating at k=5 and k=4 covers full and one-target-loss cases.
        if max_k - k > 1:
            break
        for candidate_indices in _combinations(list(range(len(candidate_objects))), k):
            dest = candidate_xy[list(candidate_indices)]
            for layout_indices in _combinations(list(range(len(layout_xy))), k):
                for permuted_indices in _permutations(list(layout_indices), k):
                    source_perm = layout_xy[list(permuted_indices)]
                    theta, translation, rms = _similarity_fit(source_perm, dest)
                    if rms < best_rms:
                        best_rms = rms
                        best = {
                            "theta": theta,
                            "translation": translation,
                            "rms": rms,
                            "layout_ids": tuple(int(i) for i in permuted_indices),
                            "candidate_indices": tuple(int(i) for i in candidate_indices),
                            "k": k,
                        }
                    current = best_by_k.get(k)
                    if current is None or rms < current[1]:
                        best_by_k[k] = (
                            {
                                "theta": theta,
                                "translation": translation,
                                "rms": rms,
                                "layout_ids": tuple(int(i) for i in permuted_indices),
                                "candidate_indices": tuple(int(i) for i in candidate_indices),
                                "k": k,
                            },
                            rms,
                        )

    if best is None:
        return {
            "ok": False,
            "reason_code": "E_TRACK_INSUFFICIENT",
            "reason": "无法形成与出厂特征布局一致的点集",
            "matched": [],
            "matched_count": 0,
        }

    # Prefer the largest consistent fiducial set.  A four-point subset often
    # has a slightly lower numerical RMS even when all five points are present;
    # minimizing RMS alone would silently hide a marker.
    chosen = None
    for k in range(max_k, min_matched_points - 1, -1):
        entry = best_by_k.get(k)
        if entry is not None and entry[1] <= max_match_rms_px:
            chosen = entry[0]
            break
    if chosen is not None:
        best = chosen
        best_rms = float(best["rms"])

    body_center = np.asarray(best["translation"], dtype=np.float64)
    if not (140.0 <= body_center[0] <= 500.0 and 80.0 <= body_center[1] <= 430.0):
        return {
            "ok": False,
            "reason_code": "E_TRACK_INSUFFICIENT",
            "reason": "刚性配准中心落在浮标有效区域外",
            "matched": [],
            "matched_count": int(best["k"]),
            "best_rms": _round(best_rms),
        }
    if best_rms > max_match_rms_px or best["k"] < min_matched_points:
        return {
            "ok": False,
            "reason_code": "E_TRACK_INSUFFICIENT",
            "reason": f"特征配准残差 {best_rms:.3f}px 超过容差 {max_match_rms_px}px",
            "matched": [],
            "matched_count": int(best["k"]),
            "best_rms": _round(best_rms),
        }

    rotation = np.array(
        [[math.cos(best["theta"]), -math.sin(best["theta"])], [math.sin(best["theta"]), math.cos(best["theta"])]],
        dtype=np.float64,
    )
    matched = []
    residuals = []
    for layout_index, candidate_index in zip(best["layout_ids"], best["candidate_indices"]):
        expected = layout_xy[layout_index] @ rotation.T + body_center
        actual = candidate_xy[candidate_index]
        residual = float(np.linalg.norm(expected - actual))
        residuals.append(residual)
        matched.append(
            {
                **candidate_objects[candidate_index],
                "id": int(layout_index),
                "name": layout[layout_index]["name"],
                "expected_x": _round(expected[0], 4),
                "expected_y": _round(expected[1], 4),
                "residual_px": _round(residual, 4),
                "matched": True,
            }
        )

    matched_ids = [item["id"] for item in matched]
    missing_ids = [i for i in range(len(layout_xy)) if i not in matched_ids]
    return {
        "ok": True,
        "reason_code": None,
        "matched": matched,
        "matched_count": len(matched),
        "matched_ids": matched_ids,
        "missing_ids": missing_ids,
        "theta_deg": _round(math.degrees(best["theta"]), 6),
        "body_center": [_round(body_center[0], 4), _round(body_center[1], 4)],
        "rms_residual_px": _round(best_rms, 4),
        "max_residual_px": _round(max(residuals) if residuals else 0.0, 4),
        "best_k": int(best["k"]),
    }


def _combinations(items: list[int], length: int) -> list[tuple[int, ...]]:
    if length == 0:
        return [()]
    if length > len(items):
        return []
    result: list[tuple[int, ...]] = []
    for index in range(len(items) - length + 1):
        for tail in _combinations(items[index + 1 :], length - 1):
            result.append((items[index],) + tail)
    return result
