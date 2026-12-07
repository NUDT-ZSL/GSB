"""Deterministic cavitation candidate segmentation using only NumPy and Pillow."""

import math

import numpy as np
from PIL import Image, ImageFilter

from .mask_utils import (
    binary_dilate,
    binary_erode,
    binary_open,
    fill_holes,
    label_components,
    mask_area_pixels,
    mask_summary,
)


def estimate_background(image, median_size):
    """Estimate slowly varying steel background while removing thin defects."""

    source = Image.fromarray(np.asarray(image, dtype=np.uint8), mode="L")
    filtered = source.filter(ImageFilter.MedianFilter(size=int(median_size)))
    return np.asarray(filtered, dtype=np.float64)


def _component_metrics(mask, residual):
    area = int(mask.sum())
    ys, xs = np.nonzero(mask)
    if area == 0:
        return None
    values = residual[mask]
    bbox = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    bbox_area = (bbox[2] - bbox[0] + 1) * (bbox[3] - bbox[1] + 1)
    x_centered = xs.astype(np.float64) - xs.mean()
    y_centered = ys.astype(np.float64) - ys.mean()
    covariance = np.array(
        [
            [np.mean(x_centered * x_centered), np.mean(x_centered * y_centered)],
            [np.mean(x_centered * y_centered), np.mean(y_centered * y_centered)],
        ],
        dtype=np.float64,
    )
    eigenvalues = np.linalg.eigvalsh(covariance)
    major = max(float(eigenvalues[-1]), 1e-6)
    minor = max(float(eigenvalues[0]), 1e-6)
    elongation = math.sqrt(major / minor)
    return {
        "area_px": area,
        "bbox_xyxy": bbox,
        "bbox_area_px": int(bbox_area),
        "fill_ratio": round(area / float(max(bbox_area, 1)), 6),
        "centroid_xy": [round(float(xs.mean()), 4), round(float(ys.mean()), 4)],
        "mean_contrast": round(float(values.mean()), 6),
        "max_contrast": round(float(values.max()), 6),
        "elongation": round(float(elongation), 6),
        "quality": round(float(values.mean() + 0.015 * math.sqrt(area)), 6),
    }


def _overlap_metrics(first, second):
    intersection = int(np.logical_and(first, second).sum())
    first_area = int(first.sum())
    second_area = int(second.sum())
    union = first_area + second_area - intersection
    iou = intersection / float(max(union, 1))
    containment = intersection / float(max(min(first_area, second_area), 1))
    return iou, containment, intersection


def _raw_candidates(image, residual, segmentation_config):
    candidates = []
    candidate_counter = 0
    prefiltered_small_count = 0
    min_raw_area = int(segmentation_config["min_area_px"])
    height, width = image.shape
    for threshold in segmentation_config["contrast_thresholds"]:
        raw = residual >= float(threshold)
        closing_radius = int(segmentation_config.get("closing_radius_px", 0))
        if closing_radius > 0:
            closed = binary_erode(binary_dilate(raw, closing_radius), closing_radius)
        else:
            closed = raw
        labels, components = label_components(closed, connectivity=8)
        for component in components:
            candidate_counter += 1
            if len(component) < min_raw_area:
                prefiltered_small_count += 1
                continue
            region = np.zeros((height, width), dtype=bool)
            ys = component[:, 0]
            xs = component[:, 1]
            region[ys, xs] = True
            region = fill_holes(region)
            metrics = _component_metrics(region, residual)
            if metrics is None:
                continue
            candidates.append(
                {
                    "candidate_id": "C%04d" % candidate_counter,
                    "threshold": float(threshold),
                    "mask": region,
                    **metrics,
                }
            )
    return candidates, prefiltered_small_count


def _nms(candidates, segmentation_config):
    ordered = sorted(
        candidates,
        key=lambda item: (
            -item["area_px"],
            -item["quality"],
            item["candidate_id"],
        ),
    )
    kept = []
    logs = []
    for candidate in ordered:
        suppressed_by = None
        for accepted in kept:
            iou, containment, intersection = _overlap_metrics(
                candidate["mask"], accepted["mask"]
            )
            if (
                iou >= float(segmentation_config["nms_iou_threshold"])
                or containment >= float(
                    segmentation_config["nms_containment_threshold"]
                )
            ):
                suppressed_by = {
                    "kept_candidate_id": accepted["candidate_id"],
                    "suppressed_candidate_id": candidate["candidate_id"],
                    "iou": round(float(iou), 6),
                    "containment": round(float(containment), 6),
                    "intersection_px": int(intersection),
                    "reason": "duplicate_overlap_nms",
                }
                break
        if suppressed_by is not None:
            logs.append(suppressed_by)
            for accepted in kept:
                if accepted["candidate_id"] == suppressed_by["kept_candidate_id"]:
                    accepted.setdefault("contained_candidates", []).append(candidate)
        else:
            candidate["merged_candidate_ids"] = [candidate["candidate_id"]]
            candidate["nms_suppressed_candidates"] = []
            candidate["contained_candidates"] = []
            kept.append(candidate)
    return kept, logs


def _suppress_and_trim(candidates, residual, segmentation_config):
    output = []
    suppressed = []
    for candidate in candidates:
        mask = candidate["mask"]
        common_evidence = {
            "candidate_id": candidate["candidate_id"],
            "source_threshold": candidate["threshold"],
            "mask_summary": mask_summary(mask, residual),
            "elongation": candidate["elongation"],
            "fill_ratio": candidate["fill_ratio"],
            "_evidence_mask": mask,
        }
        if candidate["area_px"] < int(segmentation_config["min_area_px"]):
            suppressed.append(
                {
                    **common_evidence,
                    "reason": "area_too_small",
                    "threshold_value": int(segmentation_config["min_area_px"]),
                }
            )
            continue
        if (
            candidate["max_contrast"] < float(segmentation_config["min_peak_contrast"])
            or candidate["mean_contrast"]
            < float(segmentation_config["min_mean_contrast"])
        ):
            suppressed.append(
                {
                    **common_evidence,
                    "reason": "contrast_close_to_background",
                    "min_peak_contrast": float(
                        segmentation_config["min_peak_contrast"]
                    ),
                    "min_mean_contrast": float(
                        segmentation_config["min_mean_contrast"]
                    ),
                }
            )
            continue
        if (
            candidate["area_px"] >= int(segmentation_config["coating_min_area_px"])
            and candidate["max_contrast"]
            < float(segmentation_config["coating_max_peak_contrast"])
            and candidate["fill_ratio"]
            >= float(segmentation_config["coating_min_fill_ratio"])
        ):
            suppressed.append(
                {
                    **common_evidence,
                    "reason": "coating_spall_low_directional_contrast",
                }
            )
            continue

        oil_evidence = None
        selection_strategy = "none"
        if candidate["elongation"] >= float(
            segmentation_config["oil_elongation_threshold"]
        ):
            opened = binary_open(
                mask, int(segmentation_config["oil_opening_radius_px"])
            )
            opened_labels, opened_components = label_components(opened, connectivity=8)
            compact_components = []
            for component in opened_components:
                if len(component) < int(segmentation_config["min_area_px"]):
                    continue
                compact = np.zeros_like(mask)
                compact[component[:, 0], component[:, 1]] = True
                compact = fill_holes(compact)
                compact_components.append(compact)
            if compact_components:
                compact_union = np.zeros_like(mask)
                for compact in compact_components:
                    compact_union |= compact
                compact_metric = _component_metrics(compact_union, residual)
                selection_strategy = "opening_removed_thin_overlap"
                # If an elongated candidate still contains a broad artifact
                # after opening (for example an adjacent coating patch), use
                # the compact high-threshold duplicate candidate instead.
                if (
                    compact_metric is not None
                    and compact_metric["elongation"]
                    >= float(segmentation_config["oil_elongation_threshold"])
                ):
                    alternatives = [
                        item
                        for item in candidate.get("contained_candidates", [])
                        if item["elongation"] <= 1.7
                        and item["area_px"]
                        >= max(
                            int(segmentation_config["min_area_px"]),
                            int(0.25 * candidate["area_px"]),
                        )
                    ]
                    if alternatives:
                        selected = max(
                            alternatives,
                            key=lambda item: (
                                item["area_px"],
                                item["quality"],
                                item["candidate_id"],
                            ),
                        )
                        compact_union = selected["mask"]
                        selection_strategy = "compact_nested_candidate"
                oil_evidence = mask & ~binary_dilate(compact_union, 1)
                mask = compact_union
            else:
                oil_evidence = mask.copy()
                selection_strategy = "elongated_no_compact_core"
                suppressed.append(
                    {
                        **common_evidence,
                        "reason": "oil_streak_elongated_no_compact_core",
                    }
                )
                continue

        trimmed_metrics = _component_metrics(mask, residual)
        if trimmed_metrics is None or trimmed_metrics["area_px"] < int(
            segmentation_config["min_area_px"]
        ):
            suppressed.append(
                {
                    **common_evidence,
                    "reason": "oil_trim_removed_all_compact_pixels",
                }
            )
            continue
        final_metrics = {
            **candidate,
            **trimmed_metrics,
            "original_area_px": candidate["area_px"],
            "oil_evidence_mask": oil_evidence,
            "oil_interaction": oil_evidence is not None,
            "trim_selection_strategy": selection_strategy,
            "trimmed_pixels_px": (
                int(oil_evidence.sum()) if oil_evidence is not None else 0
            ),
        }
        final_metrics["mask"] = mask
        final_metrics["mean_contrast"] = round(
            float(residual[mask].mean()), 6
        )
        final_metrics["max_contrast"] = round(float(residual[mask].max()), 6)
        output.append(final_metrics)
    return output, suppressed


def segment_image(image, segmentation_config):
    """Return per-instance masks, NMS evidence, and suppressed candidates."""

    grayscale = np.asarray(image, dtype=np.uint8)
    residual = estimate_background(
        grayscale, int(segmentation_config["background_median_size"])
    ) - grayscale.astype(np.float64)
    raw_candidates, prefiltered_small_count = _raw_candidates(
        grayscale, residual, segmentation_config
    )
    nms_kept, nms_logs = _nms(raw_candidates, segmentation_config)
    final_candidates, suppressed = _suppress_and_trim(
        nms_kept, residual, segmentation_config
    )

    final_candidates = sorted(
        final_candidates,
        key=lambda item: (
            item["centroid_xy"][1],
            item["centroid_xy"][0],
            item["candidate_id"],
        ),
    )
    return {
        "image": grayscale,
        "residual": residual,
        "instances": final_candidates,
        "nms_logs": nms_logs,
        "suppressed": suppressed,
        "candidate_count": int(len(raw_candidates)),
        "prefiltered_small_candidate_count": int(prefiltered_small_count),
    }


def instance_score(mask, residual):
    """Small helper used by pipeline diagnostics and stable labelling."""

    metrics = _component_metrics(np.asarray(mask, dtype=bool), residual)
    return 0.0 if metrics is None else metrics["quality"]
