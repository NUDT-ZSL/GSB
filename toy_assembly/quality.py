from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from scipy import ndimage

from .utils import load_gray, save_gray, write_json


def _mask_bbox(mask: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def _centroid(mask: np.ndarray) -> list[float]:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return [0.0, 0.0]
    return [float(xs.mean()), float(ys.mean())]


def detect_seams(
    view_result: dict[str, Any],
    parts_by_id: dict[str, Any],
    results_dir: Path,
) -> dict[str, Any]:
    view_id = view_result["view_id"]
    part_ids = sorted(parts_by_id)
    seams: list[dict[str, Any]] = []
    overlay = np.zeros((0, 0), dtype=np.float32)

    for index, first_id in enumerate(part_ids):
        first = parts_by_id[first_id]
        truth_a = load_gray(first.truth_mask_path) > 0.5
        if overlay.size == 0:
            overlay = np.zeros(truth_a.shape, dtype=np.float32)
        for second_id in part_ids[index + 1 :]:
            second = parts_by_id[second_id]
            # Transparent overlays are material mixes rather than assembled
            # opaque contact seams.  Seam QC is intentionally scoped to opaque
            # neighbours.
            if first.opacity < 0.999 or second.opacity < 0.999:
                continue
            truth_b = load_gray(second.truth_mask_path) > 0.5
            contact_core = ndimage.binary_dilation(truth_a, iterations=1) & ndimage.binary_dilation(
                truth_b, iterations=1
            )
            if not contact_core.any():
                continue

            first_part_dir = results_dir / "views" / view_id / "parts" / first_id
            second_part_dir = results_dir / "views" / view_id / "parts" / second_id
            estimate_a = (
                load_gray(first_part_dir / "mask.png") > 0.5
                if (first_part_dir / "mask.png").exists()
                else np.zeros_like(truth_a)
            )
            estimate_b = (
                load_gray(second_part_dir / "mask.png") > 0.5
                if (second_part_dir / "mask.png").exists()
                else np.zeros_like(truth_b)
            )
            search_zone = ndimage.binary_dilation(contact_core, iterations=3)
            adhesion = estimate_a & estimate_b & search_zone
            dilation_bridge = (
                ndimage.binary_dilation(estimate_a, iterations=1)
                & ndimage.binary_dilation(estimate_b, iterations=1)
                & search_zone
            )
            a_into_b = estimate_a & truth_b & search_zone
            b_into_a = estimate_b & truth_a & search_zone
            adhesion_area = int(np.count_nonzero(adhesion))
            invasion_area = int(np.count_nonzero(a_into_b) + np.count_nonzero(b_into_a))
            seam_length = int(np.count_nonzero(contact_core))
            manual_review = adhesion_area > 0 or invasion_area > 5
            seam = {
                "view_id": view_id,
                "part_a": first_id,
                "part_b": second_id,
                "location_xy": _centroid(contact_core),
                "bbox_xyxy": _mask_bbox(contact_core),
                "contact_length_px": seam_length,
                "adhesion_area_px": adhesion_area,
                "adhesion_ratio": adhesion_area / max(seam_length, 1),
                "dilation_bridge_px": int(np.count_nonzero(dilation_bridge)),
                "a_into_b_px": int(np.count_nonzero(a_into_b)),
                "b_into_a_px": int(np.count_nonzero(b_into_a)),
                "mutual_invasion_px": invasion_area,
                "manual_review_required": bool(manual_review),
                "review_reason": (
                    "mask_adhesion"
                    if adhesion_area > 0
                    else "mutual_mask_invasion"
                    if invasion_area > 5
                    else "none"
                ),
            }
            seams.append(seam)
            overlay[contact_core] = np.maximum(overlay[contact_core], 0.55)
            if adhesion.any():
                overlay[adhesion] = 1.0

    if overlay.size:
        save_gray(results_dir / "views" / view_id / "seams.png", overlay)
    manual = [seam for seam in seams if seam["manual_review_required"]]
    return {
        "view_id": view_id,
        "seam_count": len(seams),
        "manual_review_count": len(manual),
        "seams": seams,
        "manual_review_seams": manual,
    }


def aggregate_contamination(view_results: list[dict[str, Any]]) -> dict[str, Any]:
    attribution: list[dict[str, Any]] = []
    by_part: list[dict[str, Any]] = []
    for view in view_results:
        for part_id, part in view["parts"].items():
            contamination = part["metrics"].get("contamination")
            if not contamination:
                continue
            item = {
                "view_id": view["view_id"],
                "part_id": part_id,
                "material": contamination["material"],
                "interior": contamination["interior"],
                "edge_transition": contamination["edge_transition"],
            }
            by_part.append(item)
            for entry in contamination["attribution"]:
                attribution.append(
                    {
                        "view_id": view["view_id"],
                        "part_id": part_id,
                        "material": contamination["material"],
                        **entry,
                    }
                )
    return {"parts": by_part, "attribution": attribution}


def _quality_core(report: dict[str, Any]) -> dict[str, Any]:
    core_views = []
    for view in report.get("views", []):
        core_views.append(
            {
                "view_id": view["view_id"],
                "parts": {
                    part_id: {
                        "mask": part["metrics"].get("mask", {}),
                        "alpha": part["metrics"].get("alpha", {}),
                        "contamination": part["metrics"].get("contamination", {}),
                    }
                    for part_id, part in sorted(view.get("parts", {}).items())
                },
                "composite_checks": view.get("composite_checks", {}),
            }
        )
    return {
        "seed": report.get("seed"),
        "dataset_digest": report.get("dataset", {}).get("digest"),
        "views": core_views,
        "seams": report.get("seams", {}),
        "contamination": report.get("contamination", {}),
        "summary": report.get("summary", {}),
    }


def quality_digest(report: dict[str, Any]) -> str:
    payload = json.dumps(_quality_core(report), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def dataset_digest(dataset_dir: Path, manifest: dict[str, Any]) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    for view in manifest.get("views", []):
        relative_paths = [view["image"], view["background"]]
        for placement in view.get("parts", {}).values():
            relative_paths.extend(placement.get("truth", {}).values())
        for relative in sorted(set(relative_paths)):
            path = dataset_dir / relative
            if path.exists():
                digest.update(relative.encode("utf-8"))
                digest.update(path.read_bytes())
    return digest.hexdigest()


def build_quality_report(
    manifest: dict[str, Any],
    dataset_dir: Path,
    results_dir: Path,
    view_results: list[dict[str, Any]],
    part_contexts: dict[str, dict[str, Any]],
    business_errors: list[dict[str, Any]],
    impact: dict[str, Any],
) -> dict[str, Any]:
    seam_results = []
    for view in view_results:
        seam_results.append(
            detect_seams(view, part_contexts[view["view_id"]]["parts"], results_dir)
        )
    contamination = aggregate_contamination(view_results)

    all_mask_metrics = [
        part["metrics"]["mask"]
        for view in view_results
        for part in view["parts"].values()
        if part["metrics"].get("mask")
    ]
    all_alpha_metrics = [
        part["metrics"]["alpha"]
        for view in view_results
        for part in view["parts"].values()
        if part["metrics"].get("alpha")
    ]
    ious = [metrics["iou"] for metrics in all_mask_metrics]
    alpha_maes = [metrics["alpha_residual_mae"] for metrics in all_alpha_metrics]
    psnrs = [view["composite_checks"]["composite_psnr_db"] for view in view_results]
    background_preserved = all(
        view["composite_checks"]["background"]["background_preserved"] for view in view_results
    )
    all_seams = [seam for view in seam_results for seam in view["seams"]]
    manual_seams = [seam for seam in all_seams if seam["manual_review_required"]]
    translucent_parts = [
        entry
        for entry in contamination["parts"]
        if entry["material"] in {"translucent", "translucent_highlight"}
    ]
    translucent_attribution = [
        entry
        for entry in contamination["attribution"]
        if entry["material"] in {"translucent", "translucent_highlight"}
    ]

    checks = [
        {
            "name": "mean_mask_iou",
            "passed": bool(ious and float(np.mean(ious)) >= 0.90),
            "actual": float(np.mean(ious)) if ious else 0.0,
            "threshold": 0.90,
        },
        {
            "name": "min_mask_iou",
            "passed": bool(ious and float(np.min(ious)) >= 0.85),
            "actual": float(np.min(ious)) if ious else 0.0,
            "threshold": 0.85,
        },
        {
            "name": "alpha_band_mae",
            "passed": bool(alpha_maes and float(np.max(alpha_maes)) <= 0.10),
            "actual": float(np.max(alpha_maes)) if alpha_maes else 0.0,
            "threshold": 0.10,
        },
        {
            "name": "composite_psnr_min_db",
            "passed": bool(psnrs and float(np.min(psnrs)) >= 35.0),
            "actual": float(np.min(psnrs)) if psnrs else 0.0,
            "threshold": 35.0,
        },
        {
            "name": "background_preserved",
            "passed": bool(background_preserved),
            "actual": background_preserved,
            "threshold": True,
        },
        {
            "name": "translucent_attribution_complete",
            "passed": len(translucent_attribution) >= 2 * len(translucent_parts) and len(translucent_parts) >= 2,
            "actual": len(translucent_attribution),
            "threshold": 2 * len(translucent_parts),
        },
    ]
    passed = all(check["passed"] for check in checks)
    status = (
        "pass"
        if passed and not business_errors and not manual_seams
        else "pass_with_review"
        if passed
        else "review"
    )
    report: dict[str, Any] = {
        "schema": "toy-assembly-quality-report-v1",
        "seed": manifest.get("seed"),
        "dataset": {
            "format": manifest.get("format"),
            "canvas": manifest.get("canvas"),
            "digest": dataset_digest(dataset_dir, manifest),
            "steps": manifest.get("steps", []),
        },
        "business_errors": business_errors,
        "business_error_codes": sorted({error["code"] for error in business_errors}),
        "impact": impact,
        "views": view_results,
        "seams": {
            "total": len(all_seams),
            "manual_review_count": len(manual_seams),
            "views": seam_results,
            "manual_review_list": manual_seams,
        },
        "contamination": contamination,
        "summary": {
            "part_count": len(all_mask_metrics),
            "view_count": len(view_results),
            "mask_iou_mean": float(np.mean(ious)) if ious else 0.0,
            "mask_iou_min": float(np.min(ious)) if ious else 0.0,
            "mask_area_deviation_px_total": int(
                sum(metrics["area_deviation_px"] for metrics in all_mask_metrics)
            ),
            "alpha_band_mae_max": float(np.max(alpha_maes)) if alpha_maes else 0.0,
            "composite_psnr_min_db": float(np.min(psnrs)) if psnrs else 0.0,
            "composite_psnr_mean_db": float(np.mean(psnrs)) if psnrs else 0.0,
            "background_preserved_all": bool(background_preserved),
            "seam_count": len(all_seams),
            "seam_manual_review_count": len(manual_seams),
            "translucent_part_count": len(translucent_parts),
            "contamination_attribution_count": len(translucent_attribution),
            "business_error_count": len(business_errors),
            "status": status,
        },
        "acceptance": {"passed": passed, "checks": checks},
    }
    report["quality_digest"] = quality_digest(report)
    return report


def persist_report(
    report: dict[str, Any],
    results_dir: Path,
    *,
    extra: dict[str, Any] | None = None,
) -> None:
    if extra:
        report = {**report, **extra}
        report["quality_digest"] = quality_digest(report)
    write_json(results_dir / "quality_report.json", report)
    write_json(results_dir / "report.json", report)
    write_json(results_dir / "contamination.json", report["contamination"])
    write_json(results_dir / "seams.json", report["seams"])

    with (results_dir / "parts.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "view_id",
                "part_id",
                "step",
                "material",
                "iou",
                "area_deviation_px",
                "missed_px",
                "false_positive_px",
                "alpha_residual_mae",
                "composite_psnr_db",
                "background_preserved",
            ]
        )
        for view in report["views"]:
            for part_id, part in sorted(view["parts"].items()):
                metrics = part["metrics"]
                writer.writerow(
                    [
                        view["view_id"],
                        part_id,
                        part["step"],
                        part["material"],
                        metrics.get("mask", {}).get("iou", ""),
                        metrics.get("mask", {}).get("area_deviation_px", ""),
                        metrics.get("mask", {}).get("missed_px", ""),
                        metrics.get("mask", {}).get("false_positive_px", ""),
                        metrics.get("alpha", {}).get("alpha_residual_mae", ""),
                        view["composite_checks"]["composite_psnr_db"],
                        view["composite_checks"]["background"]["background_preserved"],
                    ]
                )

    with (results_dir / "seams.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "view_id",
                "part_a",
                "part_b",
                "location_x",
                "location_y",
                "contact_length_px",
                "adhesion_area_px",
                "a_into_b_px",
                "b_into_a_px",
                "manual_review_required",
            ]
        )
        for view in report["seams"]["views"]:
            for seam in view["seams"]:
                writer.writerow(
                    [
                        seam["view_id"],
                        seam["part_a"],
                        seam["part_b"],
                        seam["location_xy"][0],
                        seam["location_xy"][1],
                        seam["contact_length_px"],
                        seam["adhesion_area_px"],
                        seam["a_into_b_px"],
                        seam["b_into_a_px"],
                        seam["manual_review_required"],
                    ]
                )

    with (results_dir / "contamination.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "view_id",
                "part_id",
                "material",
                "region",
                "pixel_count",
                "contaminated_pixels",
                "background_projection_mean",
                "foreground_color_error_mean",
                "attribution",
            ]
        )
        for entry in report["contamination"]["attribution"]:
            writer.writerow(
                [
                    entry["view_id"],
                    entry["part_id"],
                    entry["material"],
                    entry["region"],
                    entry["pixel_count"],
                    entry["contaminated_pixels"],
                    entry["background_projection_mean"],
                    entry.get("foreground_color_error_mean", ""),
                    entry["attribution"],
                ]
            )

