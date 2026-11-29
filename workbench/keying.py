from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import ensure_dir, save_json, save_npy


def _border_pixels(frames: np.ndarray, border: int = 4) -> np.ndarray:
    sample = frames[:, :border, :, :].reshape(-1, 3)
    sample = np.concatenate(
        [
            sample,
            frames[:, -border:, :, :].reshape(-1, 3),
            frames[:, border:-border, :border, :].reshape(-1, 3),
            frames[:, border:-border, -border:, :].reshape(-1, 3),
        ],
        axis=0,
    )
    return sample


def estimate_background(frames: np.ndarray, border: int = 4) -> np.ndarray:
    return np.median(_border_pixels(frames, border), axis=0).astype(np.float32)


def _rgb_to_ycbcr(rgb: np.ndarray) -> np.ndarray:
    array = np.asarray(rgb, dtype=np.float32)
    red = array[..., 0]
    green = array[..., 1]
    blue = array[..., 2]
    y = 0.299 * red + 0.587 * green + 0.114 * blue
    cb = 128.0 - 0.168736 * red - 0.331264 * green + 0.5 * blue
    cr = 128.0 + 0.5 * red - 0.418688 * green - 0.081312 * blue
    return np.stack([y, cb, cr], axis=-1)


def _neighbor_dilate(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    result = np.asarray(mask, dtype=bool)
    for _ in range(iterations):
        pad_width = ((0, 0),) * (result.ndim - 2) + ((1, 1), (1, 1))
        padded = np.pad(result, pad_width, mode="constant", constant_values=False)
        expanded = np.zeros_like(result)
        for dy in range(3):
            for dx in range(3):
                expanded |= padded[
                    ...,
                    dy : dy + result.shape[-2],
                    dx : dx + result.shape[-1],
                ]
        result = expanded
    return result


def _neighbor_erode(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    result = np.asarray(mask, dtype=bool)
    for _ in range(iterations):
        pad_width = ((0, 0),) * (result.ndim - 2) + ((1, 1), (1, 1))
        padded = np.pad(result, pad_width, mode="constant", constant_values=True)
        eroded = np.ones_like(result)
        for dy in range(3):
            for dx in range(3):
                eroded &= padded[
                    ...,
                    dy : dy + result.shape[-2],
                    dx : dx + result.shape[-1],
                ]
        result = eroded
    return result


def _components(mask: np.ndarray) -> list[np.ndarray]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components: list[np.ndarray] = []
    for y, x in zip(*np.nonzero(mask)):
        if visited[y, x]:
            continue
        stack = [(int(y), int(x))]
        visited[y, x] = True
        points: list[tuple[int, int]] = []
        while stack:
            cy, cx = stack.pop()
            points.append((cy, cx))
            for ny in range(max(0, cy - 1), min(height, cy + 2)):
                for nx in range(max(0, cx - 1), min(width, cx + 2)):
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
        component = np.zeros_like(mask, dtype=bool)
        if points:
            ys, xs = np.asarray(points).T
            component[ys, xs] = True
        components.append(component)
    return components


def _filter_components(
    alpha: np.ndarray,
    protect_mask: np.ndarray,
    min_area: int,
) -> tuple[np.ndarray, dict[str, int]]:
    support = alpha >= 0.22
    components = _components(support)
    if not components:
        return np.zeros_like(alpha), {"kept": 0, "removed": 0, "removed_pixels": 0}
    kept = np.zeros_like(support)
    areas = np.asarray([int(component.sum()) for component in components], dtype=np.int64)
    largest = int(np.argmax(areas))
    kept |= components[largest]
    kept_count = 1
    removed_count = 0
    removed_pixels = 0
    for index, component in enumerate(components):
        if index == largest:
            continue
        touches_protect = bool(np.logical_and(component, protect_mask).any())
        if areas[index] >= min_area or touches_protect:
            kept |= component
            kept_count += 1
        else:
            removed_count += 1
            removed_pixels += int(areas[index])
    return np.where(kept, alpha, 0.0).astype(np.float32), {
        "kept": kept_count,
        "removed": removed_count,
        "removed_pixels": removed_pixels,
    }


def _protected_keypoint_mask(
    keypoints: np.ndarray, height: int, width: int, radius: float = 5.0
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    protect = np.zeros((height, width), dtype=bool)
    radius_sq = float(radius) ** 2
    for x, y in np.asarray(keypoints, dtype=np.float32):
        protect |= (xx - x) ** 2 + (yy - y) ** 2 <= radius_sq
    return protect


def _spatial_color_clusters(
    rgb: np.ndarray, background: np.ndarray, iterations: int = 6
) -> tuple[np.ndarray, dict[str, Any]]:
    """Two-cluster RGB+position k-means, seeded from background and foreground."""
    height, width = rgb.shape[:2]
    pixels = rgb.reshape(-1, 3).astype(np.float32)
    yy, xx = np.mgrid[0:height, 0:width]
    positions = np.stack([xx.ravel(), yy.ravel()], axis=1).astype(np.float32)
    distance = np.linalg.norm(pixels - background[None, :], axis=1)
    seed_support = distance > 6.0
    if int(seed_support.sum()) < 24:
        return np.zeros((height, width), dtype=bool), {
            "method": "rgb-distance-fallback",
            "iterations": 0,
        }

    features = np.concatenate(
        [
            pixels / 255.0,
            positions / np.array([float(width), float(height)], dtype=np.float32) * 0.32,
        ],
        axis=1,
    )
    bg_feature = np.concatenate([background / 255.0, np.zeros(2, dtype=np.float32)])
    fg_seed_index = int(np.argmax(distance))
    centers = np.stack([bg_feature, features[fg_seed_index]], axis=0).astype(np.float32)
    for _ in range(iterations):
        distances = np.linalg.norm(features[:, None, :] - centers[None, :, :], axis=2)
        assignment = np.argmin(distances, axis=1)
        for cluster in range(2):
            selected = assignment == cluster
            if selected.any():
                centers[cluster] = features[selected].mean(axis=0)
    bg_color_distance = float(np.linalg.norm(centers[0, :3] * 255.0 - background))
    fg_color_distance = float(np.linalg.norm(centers[1, :3] * 255.0 - background))
    foreground_cluster = 1 if fg_color_distance >= bg_color_distance else 0
    candidate = (assignment == foreground_cluster).reshape(height, width)
    candidate &= (distance.reshape(height, width) > 8.0)
    return candidate, {
        "method": "rgb-position-kmeans",
        "iterations": iterations,
        "foreground_cluster": foreground_cluster,
        "cluster_centers_rgb": (centers[:, :3] * 255.0).round(3).tolist(),
    }


def _diffuse_edge_foreground(
    rgb: np.ndarray,
    core_mask: np.ndarray,
    candidate_mask: np.ndarray,
    global_foreground: np.ndarray,
    iterations: int = 7,
) -> np.ndarray:
    known = core_mask.copy()
    foreground = np.where(known[..., None], rgb, 0.0).astype(np.float32)
    for _ in range(iterations):
        color_sum = np.zeros_like(foreground)
        count = np.zeros(known.shape, dtype=np.float32)
        padded_color = np.pad(foreground, ((1, 1), (1, 1), (0, 0)), mode="edge")
        padded_known = np.pad(known, 1, mode="constant", constant_values=False)
        for dy in range(3):
            for dx in range(3):
                if dx == 1 and dy == 1:
                    continue
                neighbor_known = padded_known[
                    dy : dy + known.shape[0], dx : dx + known.shape[1]
                ]
                neighbor_color = padded_color[
                    dy : dy + known.shape[0], dx : dx + known.shape[1]
                ]
                color_sum += neighbor_color * neighbor_known[..., None]
                count += neighbor_known.astype(np.float32)
        grow = (~known) & candidate_mask & (count > 0)
        if not np.any(grow):
            break
        safe_count = np.maximum(count, 1.0)
        foreground[grow] = (color_sum[grow] / safe_count[grow, None]).astype(np.float32)
        known |= grow
    foreground[~known] = global_foreground
    return foreground


def _median3(alpha: np.ndarray) -> np.ndarray:
    padded = np.pad(alpha, 1, mode="edge")
    stack = np.stack(
        [
            padded[dy : dy + alpha.shape[0], dx : dx + alpha.shape[1]]
            for dy in range(3)
            for dx in range(3)
        ],
        axis=0,
    )
    return np.median(stack, axis=0).astype(np.float32)


def estimate_frame_alpha(
    rgb_uint8: np.ndarray,
    keypoints: np.ndarray,
    background: np.ndarray,
    min_component_area: int = 24,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    rgb = np.asarray(rgb_uint8, dtype=np.float32)
    height, width = rgb.shape[:2]
    distance = np.linalg.norm(rgb - background[None, None, :], axis=2)
    chroma = _rgb_to_ycbcr(rgb)
    background_chroma = _rgb_to_ycbcr(background.reshape(1, 1, 3))[0, 0]
    chroma_distance = np.linalg.norm(chroma - background_chroma[None, None, :], axis=2)
    candidate, cluster_info = _spatial_color_clusters(rgb, background)
    support = candidate | (
        (distance > 11.0) & (chroma_distance > (chroma_distance[0, :].mean() + 3.0))
    )

    # High-confidence source colors come from the spatially eroded interior,
    # not from pixels that merely look far from the green background.
    core = _neighbor_erode(support, 3) & (distance > 50.0) & (chroma_distance > 12.0)
    if int(core.sum()) < 24:
        core = _neighbor_erode(support, 2) & (distance > 32.0)
    if int(core.sum()) < 24:
        core = support & (distance > 42.0)
    if int(core.sum()) < 12:
        global_foreground = background.copy()
        core = np.zeros_like(support)
    else:
        global_foreground = np.median(rgb[core], axis=0).astype(np.float32)
    local_foreground = _diffuse_edge_foreground(rgb, core, support, global_foreground)
    direction = local_foreground - background[None, None, :]
    denominator = np.sum(direction * direction, axis=2)
    numerator = np.sum((rgb - background[None, None, :]) * direction, axis=2)
    raw_alpha = np.divide(
        numerator,
        denominator,
        out=np.zeros_like(numerator),
        where=denominator > 1e-6,
    )
    raw_alpha = np.clip(raw_alpha, 0.0, 1.0)
    alpha = np.where(support & (raw_alpha > 0.025), raw_alpha, 0.0).astype(np.float32)

    safe_alpha = np.maximum(alpha, 1e-3)[..., None]
    unmixed = (rgb - (1.0 - safe_alpha) * background[None, None, :]) / safe_alpha
    unmixed = np.clip(unmixed, 0.0, 255.0)
    edge_weight = np.clip((0.9 - alpha) / 0.9, 0.0, 1.0)
    edge_weight = (0.22 + 0.38 * edge_weight)[..., None]
    decontaminated = unmixed * (1.0 - edge_weight) + local_foreground * edge_weight

    protect = _protected_keypoint_mask(keypoints, height, width, radius=5.0)
    filtered_alpha, component_info = _filter_components(
        alpha, protect, min_component_area
    )
    smoothed = _median3(filtered_alpha)
    # Keep the pre-denoise shape in keypoint neighborhoods instead of thinning joints.
    protected_target = np.maximum(filtered_alpha, smoothed)
    final_alpha = np.where(protect, protected_target, smoothed)
    final_alpha = np.where(final_alpha > 0.035, final_alpha, 0.0).astype(np.float32)
    final_alpha = np.clip(final_alpha, 0.0, 1.0)

    # Re-derive the foreground from final alpha so the saved pair is self-consistent.
    final_safe_alpha = np.maximum(final_alpha, 1e-3)[..., None]
    final_foreground = (rgb - (1.0 - final_safe_alpha) * background[None, None, :]) / final_safe_alpha
    final_foreground = np.clip(final_foreground, 0.0, 255.0)
    blend = np.clip((0.85 - final_alpha) / 0.85, 0.0, 1.0)[..., None]
    blend = 0.25 + 0.45 * blend
    final_foreground = final_foreground * (1.0 - blend) + local_foreground * blend
    final_foreground = np.where(final_alpha[..., None] > 0.0, final_foreground, 0.0)

    report = {
        "background_rgb": background.round(3).tolist(),
        **cluster_info,
        "candidate_pixels": int(candidate.sum()),
        "support_pixels": int(support.sum()),
        "core_pixels": int(core.sum()),
        "protected_pixels": int(protect.sum()),
        "components": component_info,
        "parameters": {
            "distance_threshold": 11.0,
            "soft_alpha_threshold": 0.025,
            "final_alpha_threshold": 0.035,
            "component_min_area": min_component_area,
            "foreground_diffusion_iterations": 7,
            "keypoint_protect_radius": 5.0,
        },
    }
    return final_alpha, final_foreground.astype(np.uint8), report


def estimate_sequence(
    sign_frames: np.ndarray,
    keypoints: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    frame_count, height, width = sign_frames.shape[:3]
    background = estimate_background(sign_frames)
    alpha = np.empty((frame_count, height, width), dtype=np.float32)
    foreground = np.empty((frame_count, height, width, 3), dtype=np.uint8)
    frame_reports: list[dict[str, Any]] = []
    for frame_index in range(frame_count):
        frame_alpha, frame_foreground, report = estimate_frame_alpha(
            sign_frames[frame_index], keypoints[frame_index], background
        )
        alpha[frame_index] = frame_alpha
        foreground[frame_index] = frame_foreground
        report["frame"] = frame_index
        frame_reports.append(report)
    summary = {
        "frame_count": frame_count,
        "background_rgb": background.round(3).tolist(),
        "alpha_mean": float(alpha.mean()),
        "alpha_nonzero_ratio": float((alpha > 0).mean()),
        "foreground_nonzero_ratio": float((foreground.max(axis=-1) > 0).mean()),
        "mean_protected_pixels": float(
            np.mean([item["protected_pixels"] for item in frame_reports])
        ),
        "frames": frame_reports,
    }
    return alpha, foreground, summary


def keying_quality(
    alpha: np.ndarray,
    foreground: np.ndarray,
    truth_alpha: np.ndarray,
    truth_contour: np.ndarray,
) -> dict[str, Any]:
    """Independent truth-based edge metric; truth is not used by the estimator."""
    contour = np.asarray(truth_contour, dtype=bool)
    edge_band = _neighbor_dilate(contour, 2) & ~_neighbor_erode(contour, 2)
    alpha_error = np.abs(alpha.astype(np.float32) - truth_alpha.astype(np.float32))
    edge_count = int(edge_band.sum())
    edge_alpha_mae = float(alpha_error[edge_band].mean()) if edge_count else 0.0
    hand_alpha_mae = float(alpha_error[contour].mean()) if bool(contour.any()) else 0.0
    full_alpha_mae = float(alpha_error.mean())
    predicted = alpha >= 0.5
    intersection = int(np.logical_and(predicted, contour).sum())
    union = int(np.logical_or(predicted, contour).sum())
    iou = float(intersection / union) if union else 1.0

    fg = foreground.astype(np.float32)
    green_excess = fg[..., 1] - np.maximum(fg[..., 0], fg[..., 2])
    spill_mask = edge_band & (alpha > 0.08)
    spill_count = int(spill_mask.sum())
    spill_pixels = int(np.logical_and(green_excess > 18.0, spill_mask).sum())
    spill_ratio = float(spill_pixels / spill_count) if spill_count else 0.0
    return {
        "edge_band_definition": "2-px dilation of truth contour minus 2-px erosion",
        "edge_pixels": edge_count,
        "edge_alpha_mae": edge_alpha_mae,
        "hand_alpha_mae": hand_alpha_mae,
        "full_alpha_mae": full_alpha_mae,
        "alpha_iou_at_0_5": iou,
        "chroma_spill_definition": "edge band alpha>0.08 and foreground G-max(R,B)>18",
        "chroma_spill_ratio": spill_ratio,
        "chroma_spill_pixels": spill_pixels,
        "chroma_spill_denominator": spill_count,
        "per_frame_edge_alpha_mae": [
            float(alpha_error[index][edge_band[index]].mean())
            if bool(edge_band[index].any())
            else 0.0
            for index in range(alpha.shape[0])
        ],
    }


def run_keying(
    sample_dir: str | Path,
    output_dir: str | Path,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    sample_path = Path(sample_dir)
    target = ensure_dir(output_dir)
    sign_frames = np.load(sample_path / "sign_frames.npy", allow_pickle=False)
    keypoints = np.load(sample_path / "sign_keypoints.npy", allow_pickle=False)
    truth_alpha = np.load(sample_path / "hand_alpha_truth.npy", allow_pickle=False)
    truth_contour = np.load(sample_path / "hand_contour_truth.npy", allow_pickle=False)
    alpha, foreground, summary = estimate_sequence(sign_frames, keypoints)
    quality = keying_quality(alpha, foreground, truth_alpha, truth_contour)
    save_npy(target / "alpha.npy", alpha)
    save_npy(target / "foreground.npy", foreground)
    report = {
        "alpha_file": "alpha.npy",
        "foreground_file": "foreground.npy",
        "shape": list(alpha.shape),
        "dtype": str(alpha.dtype),
        "estimation": summary,
        "truth_quality": quality,
    }
    save_json(target / "keying_report.json", report)
    return alpha, foreground, report
