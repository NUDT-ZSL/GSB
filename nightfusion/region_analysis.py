from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple

import cv2
import numpy as np

from .config import ProcessingConfig
from .fusion import FrameImage
from .io_utils import bbox_dict


def region_id(row: int, col: int) -> str:
    return f"R{row:02d}{col:02d}"


def build_region_grid(width: int, height: int, block_size: int) -> List[Dict[str, object]]:
    rows = int(math.ceil(height / block_size))
    cols = int(math.ceil(width / block_size))
    regions: List[Dict[str, object]] = []
    for row in range(rows):
        for col in range(cols):
            x0, y0 = col * block_size, row * block_size
            x1, y1 = min(width, x0 + block_size), min(height, y0 + block_size)
            regions.append(
                {
                    "id": region_id(row, col),
                    "row": row,
                    "col": col,
                    "bbox": bbox_dict(x0, y0, x1 - x0, y1 - y0),
                }
            )
    return regions


def _region_slice(region: Dict[str, object]) -> Tuple[slice, slice]:
    bbox = region["bbox"]
    return (
        slice(int(bbox["y"]), int(bbox["y"]) + int(bbox["height"])),
        slice(int(bbox["x"]), int(bbox["x"]) + int(bbox["width"])),
    )


def detect_halos(
    fused: np.ndarray,
    config: ProcessingConfig,
) -> Tuple[np.ndarray, List[Dict[str, object]]]:
    height, width = fused.shape
    core = (fused >= config.lamp_core_threshold).astype(np.uint8)
    core = cv2.morphologyEx(core, cv2.MORPH_OPEN, np.ones((2, 2), dtype=np.uint8))
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(core, 8)
    halos: List[Dict[str, object]] = []
    halo_map = np.zeros((height, width), dtype=np.uint8)
    for label in range(1, count):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area < config.lamp_min_area:
            continue
        core_bbox = bbox_dict(
            int(stats[label, cv2.CC_STAT_LEFT]),
            int(stats[label, cv2.CC_STAT_TOP]),
            int(stats[label, cv2.CC_STAT_WIDTH]),
            int(stats[label, cv2.CC_STAT_HEIGHT]),
        )
        if core_bbox["width"] > width * 0.45 or core_bbox["height"] > height * 0.45:
            continue
        cx, cy = float(centroids[label, 0]), float(centroids[label, 1])
        background_mask = (
            (np.abs(np.arange(width)[None, :] - cx) > width * 0.22)
            | (np.abs(np.arange(height)[:, None] - cy) > height * 0.28)
        )
        background = float(np.median(fused[background_mask])) if np.any(background_mask) else 0.0
        core_radius = max(core_bbox["width"], core_bbox["height"]) / 2.0
        search_radius = min(
            config.halo_max_radius_px,
            max(
                config.halo_min_radius_px,
                config.halo_search_factor * max(core_bbox["width"], core_bbox["height"]),
            ),
            min(width, height) * 0.48,
        )
        yy, xx = np.mgrid[0:height, 0:width]
        distance = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        radial_radius = core_radius
        for radius in range(max(1, int(math.ceil(core_radius))), int(search_radius) + 1, 2):
            annulus = (distance >= radius - 1) & (distance <= radius + 1)
            annulus_mean = float(fused[annulus].mean()) if np.any(annulus) else 0.0
            if annulus_mean - background >= config.lamp_halo_excess_threshold:
                radial_radius = float(radius)
            elif radius > core_radius * 1.5 and annulus_mean - background < config.lamp_halo_excess_threshold * 0.45:
                break
        radial_radius = max(float(core_radius), min(float(search_radius), radial_radius))
        bbox_radius = int(math.ceil(radial_radius))
        halo_bbox = bbox_dict(
            max(0, int(cx - bbox_radius)),
            max(0, int(cy - bbox_radius)),
            min(width - 1, int(cx + bbox_radius)) - max(0, int(cx - bbox_radius)) + 1,
            min(height - 1, int(cy + bbox_radius)) - max(0, int(cy - bbox_radius)) + 1,
        )
        local_halo = (distance <= radial_radius) & (fused > background + config.lamp_halo_excess_threshold)
        halo_map[local_halo] = 255
        halos.append(
            {
                "id": f"H{len(halos) + 1:03d}",
                "center": [round(cx, 3), round(cy, 3)],
                "core_bbox": core_bbox,
                "core_area": area,
                "background_luma": round(background, 6),
                "gradient_diffusion_radius_px": round(radial_radius, 3),
                "bbox": halo_bbox,
                "halo_pixels": int(np.count_nonzero(local_halo)),
                "excess_threshold": round(config.lamp_halo_excess_threshold, 6),
                "method": "radial luminance-gradient diffusion estimate",
            }
        )
    halos.sort(key=lambda item: int(item["core_area"]), reverse=True)
    return halo_map > 0, halos


def _local_contrast(image: np.ndarray, noise_floor: float) -> float:
    smoothed = cv2.GaussianBlur(image, (0, 0), 3.2)
    detail = image - smoothed
    return float(np.percentile(np.abs(detail), 90))


def _temporal_noise(
    frames: Sequence[FrameImage],
    weights: np.ndarray,
    region: Dict[str, object],
) -> float:
    ys, xs = _region_slice(region)
    if not frames:
        return 0.0
    image_stack = np.stack([frame.aligned[ys, xs] for frame in frames], axis=0)
    weight_stack = weights[:, ys, xs]
    valid_stack = np.stack([frame.valid[ys, xs] for frame in frames], axis=0)
    norm = np.maximum(weight_stack.sum(axis=0), 1e-6)
    weighted_mean = np.sum(weight_stack * image_stack, axis=0) / norm
    deviations = np.abs(image_stack - weighted_mean[None, :, :]) * valid_stack
    local = deviations[valid_stack]
    return float(np.median(local)) if local.size else 0.0


def classify_visibility_level(
    mean_luma: float,
    dark_fraction: float,
    contrast: float,
    effective_snr: float,
    config: ProcessingConfig,
) -> Tuple[str, bool]:
    is_dark = bool(
        mean_luma < config.dark_luma_threshold
        and dark_fraction >= config.dark_fraction_threshold
    )
    if not is_dark:
        return "identifiable", False
    if (
        contrast >= config.contrast_identifiable_threshold
        and effective_snr >= config.snr_identifiable_threshold
    ):
        return "identifiable", True
    if (
        contrast >= config.contrast_critical_threshold
        and effective_snr >= config.snr_critical_threshold
    ):
        return "critical", True
    return "unidentifiable", True


def analyze_regions(
    fused: np.ndarray,
    frames: Sequence[FrameImage],
    weights: np.ndarray,
    effective_count: np.ndarray,
    ghost_confidence: np.ndarray,
    halos: Sequence[Dict[str, object]],
    halo_mask: np.ndarray,
    config: ProcessingConfig,
    reuse: Dict[str, Dict[str, object]] | None = None,
    reuse_regions: Sequence[str] | None = None,
) -> Dict[str, object]:
    height, width = fused.shape
    grid = build_region_grid(width, height, config.region_block_size)
    reusable = set(reuse_regions or [])
    results: List[Dict[str, object]] = []
    for region in grid:
        rid = str(region["id"])
        if reuse is not None and rid in reuse and rid in reusable:
            copied = dict(reuse[rid])
            copied["recomputed"] = False
            results.append(copied)
            continue
        ys, xs = _region_slice(region)
        patch = fused[ys, xs]
        mean_luma = float(patch.mean())
        dark_fraction = float(np.mean(patch < config.dark_luma_threshold))
        contrast = _local_contrast(patch, config.noise_floor)
        temporal_noise = _temporal_noise(frames, weights, region)
        effective_frame_count = float(effective_count[ys, xs].mean())
        if frames:
            frame_contribution = {
                frame.frame_id: round(
                    float(weights[index, ys, xs].mean()), 6
                )
                for index, frame in enumerate(frames)
            }
        else:
            frame_contribution = {}
        effective_snr = contrast * math.sqrt(max(1.0, effective_frame_count)) / (
            temporal_noise + config.noise_floor
        )
        level, is_dark = classify_visibility_level(
            mean_luma, dark_fraction, contrast, effective_snr, config
        )
        halo_pixels = int(np.count_nonzero(halo_mask[ys, xs]))
        halo_fraction = halo_pixels / max(1, patch.size)
        halo_ids = []
        for halo in halos:
            hb = halo["bbox"]
            x0, y0 = int(region["bbox"]["x"]), int(region["bbox"]["y"])
            x1 = x0 + int(region["bbox"]["width"])
            y1 = y0 + int(region["bbox"]["height"])
            if (
                max(x0, int(hb["x"])) < min(x1, int(hb["x"]) + int(hb["width"]))
                and max(y0, int(hb["y"])) < min(y1, int(hb["y"]) + int(hb["height"]))
            ):
                halo_ids.append(halo["id"])
        halo_overlap = halo_fraction > 0.015
        issues: List[Dict[str, str]] = []
        if level == "unidentifiable":
            issues.append(
                {
                    "code": "unidentifiable_dark_zone",
                    "severity": "fail",
                    "message": "Dark region lacks sufficient local contrast and effective-frame SNR.",
                }
            )
        elif level == "critical":
            issues.append(
                {
                    "code": "critical_dark_zone",
                    "severity": "review",
                    "message": "Dark region is only marginally resolvable.",
                }
            )
        if is_dark and halo_overlap:
            issues.append(
                {
                    "code": "halo_spill_into_dark_zone",
                    "severity": "fail",
                    "message": "Estimated lamp halo spills into a dark region and may obscure occlusion boundaries.",
                }
            )
        nonconforming = any(issue["severity"] == "fail" for issue in issues)
        results.append(
            {
                **region,
                "recomputed": True,
                "mean_luma": round(mean_luma, 6),
                "dark_fraction": round(dark_fraction, 6),
                "local_contrast": round(contrast, 6),
                "temporal_noise": round(temporal_noise, 6),
                "effective_frame_count": round(effective_frame_count, 6),
                "effective_snr": round(effective_snr, 6),
                "is_dark": bool(is_dark),
                "visibility_level": level,
                "ceiling_level": "identifiable" if not is_dark else level,
                "is_ceiling_limited": bool(level == "unidentifiable" and is_dark and contrast > 0.012),
                "halo_ids": halo_ids,
                "halo_fraction": round(halo_fraction, 6),
                "halo_present": bool(halo_ids),
                "halo_spill": bool(is_dark and halo_overlap),
                "ghost_confidence_mean": round(float(ghost_confidence[ys, xs].mean()), 6),
                "ghost_confidence_p95": round(float(np.percentile(ghost_confidence[ys, xs], 95)), 6),
                "frame_weight_share": frame_contribution,
                "issues": issues,
                "nonconforming": bool(nonconforming),
                "conclusion": "fail" if nonconforming else ("review" if issues else "pass"),
                "conclusion_zh": "不达标" if nonconforming else ("需复核" if issues else "通过"),
            }
        )
    nonconforming = [item for item in results if item["nonconforming"]]
    reviews = [item for item in results if item["conclusion"] == "review"]
    level_counts: Dict[str, int] = {}
    for item in results:
        key = str(item["visibility_level"])
        level_counts[key] = level_counts.get(key, 0) + 1
    return {
        "regions": results,
        "level_counts": level_counts,
        "nonconforming_regions": nonconforming,
        "review_regions": reviews,
        "halos": list(halos),
        "halo_mask": halo_mask,
    }
