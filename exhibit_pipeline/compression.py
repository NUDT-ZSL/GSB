"""Compression candidate generation, measurement, and threshold grading."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image

from .color import delta_e_2000, patch_lab_statistics, srgb_to_lab
from .errors import PipelineError
from .imageops import (
    from_uint8,
    masked_mae,
    masked_psnr,
    masked_rmse,
    psnr,
    ssim,
    ssim_map,
    to_uint8,
)
from .io_utils import sha256_file


def _save_jpeg(source: np.ndarray, path: Path, quality: int, subsampling: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(source, mode="RGB").save(
        path,
        format="JPEG",
        quality=int(quality),
        subsampling=int(subsampling),
        optimize=False,
        progressive=False,
    )


def _save_webp(source: np.ndarray, path: Path, quality: int, method: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(source, mode="RGB").save(
        path,
        format="WEBP",
        quality=int(quality),
        method=int(method),
        lossless=False,
    )


def _save_png(source: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(source, mode="RGB").save(
        path,
        format="PNG",
        compress_level=6,
        optimize=False,
    )


def _decode_rgb(path: Path) -> np.ndarray:
    try:
        with Image.open(path) as image:
            decoded = image.convert("RGB")
            return np.asarray(decoded, dtype=np.uint8).copy()
    except Exception as exc:
        raise PipelineError(
            "E_IMAGE_DECODE",
            f"Compression candidate cannot be decoded: {path}",
            {"reason": str(exc)},
        ) from exc


def sample_patch_rgb(
    image: np.ndarray,
    bboxes: Iterable[Iterable[int]],
    *,
    margin_fraction: float = 0.22,
) -> np.ndarray:
    image = np.asarray(image, dtype=np.float64)
    values: list[np.ndarray] = []
    for bbox in bboxes:
        x, y, width, height = (int(value) for value in bbox)
        margin_x = max(1, int(round(width * margin_fraction)))
        margin_y = max(1, int(round(height * margin_fraction)))
        x0 = x + margin_x
        x1 = x + width - margin_x
        y0 = y + margin_y
        y1 = y + height - margin_y
        if x1 <= x0 or y1 <= y0:
            x0, x1, y0, y1 = x, x + width, y, y + height
        patch = image[y0:y1, x0:x1, :].reshape(-1, 3)
        values.append(np.median(patch, axis=0))
    return np.stack(values, axis=0)


def _actual_for_metric(metrics: dict[str, Any], metric: str) -> Any:
    if metric in metrics:
        return metrics[metric]
    edge = metrics.get("edge", {})
    if metric in edge:
        return edge[metric]
    if metric == "edge_delta_e_mean":
        return edge.get("delta_e_mean")
    return None


def _metric_label(metric: str) -> str:
    labels = {
        "psnr_db": "整体 PSNR",
        "ssim": "整体 SSIM",
        "delta_e_mean": "色卡平均 ΔE00",
        "edge_psnr_db": "边缘区 PSNR",
        "edge_delta_e_mean": "边缘区平均 ΔE00",
    }
    return labels.get(metric, metric)


def _threshold_check(
    level: str,
    metric: str,
    value: Any,
    threshold: float,
    *,
    lossless: bool,
) -> dict[str, Any]:
    operator = ">=" if metric.startswith("min_") else "<="
    threshold_metric = metric
    if metric.startswith("min_"):
        measured_metric = metric[4:]
    elif metric.startswith("max_"):
        measured_metric = metric[4:]
    else:
        measured_metric = metric
    actual = _actual_for_metric(value, measured_metric)
    if actual is None:
        no_edge_pixels = (
            measured_metric.startswith("edge_")
            and int(value.get("edge", {}).get("pixel_count", 0)) == 0
        )
        passed = bool(lossless or no_edge_pixels)
        note = (
            "边缘掩码为空，该维度不适用"
            if no_edge_pixels
            else "无损/逐像素一致，指标按无穷大或零误差处理"
        )
    else:
        numeric = float(actual)
        passed = bool(numeric >= threshold) if operator == ">=" else bool(numeric <= threshold)
        note = None
    return {
        "level": level,
        "metric": measured_metric,
        "operator": operator,
        "threshold": float(threshold),
        "actual": None if actual is None else float(actual),
        "passed": passed,
        "note": note,
    }


def grade_candidate(
    candidate: dict[str, Any],
    threshold_config: dict[str, Any],
) -> dict[str, Any]:
    lossless = bool(
        candidate.get("lossless_reference", False)
        or candidate.get("lossless_identity", False)
    )
    metrics = candidate["metrics"]

    def evaluate(level: str) -> list[dict[str, Any]]:
        level_thresholds = threshold_config.get(level)
        if not isinstance(level_thresholds, dict) or not level_thresholds:
            raise PipelineError(
                "E_CONFIG_INVALID",
                f"Candidate thresholds are missing for level '{level}'",
            )
        checks = []
        for metric, threshold in level_thresholds.items():
            if not isinstance(threshold, (int, float)):
                raise PipelineError(
                    "E_CONFIG_INVALID",
                    f"Threshold '{level}.{metric}' must be numeric",
                )
            checks.append(
                _threshold_check(
                    level,
                    metric,
                    metrics,
                    float(threshold),
                    lossless=lossless,
                )
            )
        return checks

    recommended_checks = evaluate("recommended")
    usable_checks = evaluate("usable")
    recommended_pass = all(check["passed"] for check in recommended_checks)
    usable_pass = all(check["passed"] for check in usable_checks)
    if recommended_pass:
        grade = "推荐"
        summary = "整体指标与边缘区指标均达到推荐阈值。"
    elif usable_pass:
        grade = "可用"
        summary = "推荐阈值未全部满足，但整体指标与边缘区指标均达到可用阈值。"
    else:
        grade = "拒绝"
        summary = "至少一项整体或边缘区指标未达到可用阈值。"

    triggered = [
        check for check in recommended_checks + usable_checks if not check["passed"]
    ]
    reasons = [summary]
    for check in triggered:
        actual = check["actual"]
        actual_text = "无有限值" if actual is None else f"{actual:.8g}"
        reasons.append(
            f"{_metric_label(check['metric'])}为 {actual_text}，"
            f"未满足{check['level']}阈值 {check['operator']} {check['threshold']:.8g}。"
        )
    if grade == "推荐":
        reasons = ["整体指标与边缘区指标均达到推荐阈值。"]

    candidate["grade"] = grade
    candidate["grade_summary"] = summary
    candidate["grade_reasons"] = reasons
    candidate["triggered_thresholds"] = triggered
    candidate["threshold_checks"] = recommended_checks + usable_checks
    candidate["library_disposition"] = {
        "推荐": "可入库",
        "可用": "需复核",
        "拒绝": "不入库",
    }[grade]
    candidate["library_eligible"] = grade == "推荐"
    return candidate


def generate_candidates(
    *,
    item_id: str,
    baseline_rgb: np.ndarray,
    output_item_dir: Path,
    candidate_config: dict[str, Any],
    threshold_config: dict[str, Any],
    patch_bboxes: list[list[int]],
    reference_rgb: np.ndarray,
    patch_ids: list[str],
    patch_roles: list[str],
    edge_mask: np.ndarray,
    relative_item_dir: str,
) -> list[dict[str, Any]]:
    baseline_u8 = to_uint8(baseline_rgb)
    baseline_float = from_uint8(baseline_u8)
    candidates_dir = output_item_dir / "candidates"
    candidates_dir.mkdir(parents=True, exist_ok=True)
    specifications: list[dict[str, Any]] = [
        {
            "candidate_id": "png_lossless",
            "format": "png",
            "quality": None,
            "parameters": {"lossless": True, "compress_level": 6},
            "filename": "png_lossless.png",
        }
    ]
    for quality in candidate_config["jpeg_qualities"]:
        quality = int(quality)
        specifications.append(
            {
                "candidate_id": f"jpeg_q{quality:03d}",
                "format": "jpeg",
                "quality": quality,
                "parameters": {
                    "quality": quality,
                    "subsampling": int(candidate_config["jpeg_subsampling"]),
                },
                "filename": f"jpeg_q{quality:03d}.jpg",
            }
        )
    for quality in candidate_config["webp_qualities"]:
        quality = int(quality)
        specifications.append(
            {
                "candidate_id": f"webp_q{quality:03d}",
                "format": "webp",
                "quality": quality,
                "parameters": {
                    "quality": quality,
                    "method": int(candidate_config["webp_method"]),
                    "lossless": False,
                },
                "filename": f"webp_q{quality:03d}.webp",
            }
        )

    window = int(candidate_config.get("ssim_window", 7))
    edge_percentile = float(candidate_config.get("edge_gradient_percentile", 55.0))
    if not 0.0 <= edge_percentile <= 100.0:
        raise PipelineError(
            "E_CONFIG_INVALID",
            "candidates.edge_gradient_percentile must be within [0, 100]",
        )
    records: list[dict[str, Any]] = []
    for specification in specifications:
        path = candidates_dir / specification["filename"]
        if specification["format"] == "png":
            _save_png(baseline_u8, path)
        elif specification["format"] == "jpeg":
            _save_jpeg(
                baseline_u8,
                path,
                int(specification["parameters"]["quality"]),
                int(specification["parameters"]["subsampling"]),
            )
        else:
            _save_webp(
                baseline_u8,
                path,
                int(specification["parameters"]["quality"]),
                int(specification["parameters"]["method"]),
            )
        decoded_u8 = _decode_rgb(path)
        decoded = from_uint8(decoded_u8)
        lossless_identity = bool(np.array_equal(decoded_u8, baseline_u8))
        ssim_values = ssim_map(baseline_float, decoded, window=window)
        edge_ssim = float(ssim_values[edge_mask].mean()) if np.any(edge_mask) else 1.0
        patch_observed = sample_patch_rgb(decoded, patch_bboxes)
        patch_stats = patch_lab_statistics(
            patch_ids,
            patch_roles,
            patch_observed,
            reference_rgb,
        )
        edge_delta_e = (
            float(
                delta_e_2000(
                    srgb_to_lab(baseline_float[edge_mask]),
                    srgb_to_lab(decoded[edge_mask]),
                ).mean()
            )
            if np.any(edge_mask)
            else 0.0
        )
        metrics = {
            "psnr_db": psnr(baseline_float, decoded),
            "psnr_db_is_infinite": psnr(baseline_float, decoded) is None,
            "ssim": ssim(baseline_float, decoded, window=window),
            "delta_e_mean": patch_stats["overall"]["mean"],
            "delta_e_paper": patch_stats["paper"]["mean"],
            "delta_e_ink": patch_stats["ink"]["mean"],
            "delta_e_max": patch_stats["overall"]["max"],
            "edge": {
                "psnr_db": masked_psnr(baseline_float, decoded, edge_mask),
                "psnr_db_is_infinite": masked_psnr(baseline_float, decoded, edge_mask) is None,
                "ssim": edge_ssim,
                "rmse": masked_rmse(baseline_float, decoded, edge_mask),
                "mae": masked_mae(baseline_float, decoded, edge_mask),
                "delta_e_mean": edge_delta_e,
                "pixel_count": int(np.count_nonzero(edge_mask)),
            },
        }
        metrics["edge_psnr_db"] = metrics["edge"]["psnr_db"]
        metrics["edge_delta_e_mean"] = metrics["edge"]["delta_e_mean"]
        record = {
            "candidate_id": specification["candidate_id"],
            "format": specification["format"],
            "quality": specification["quality"],
            "parameters": specification["parameters"],
            "file": f"{relative_item_dir}/candidates/{specification['filename']}",
            "file_size_bytes": int(path.stat().st_size),
            "sha256": sha256_file(path),
            "lossless_reference": bool(specification["format"] == "png" and lossless_identity),
            "lossless_identity": lossless_identity,
            "metrics": metrics,
            "color_patch_metrics": copy.deepcopy(patch_stats),
        }
        record = grade_candidate(record, threshold_config)
        records.append(record)
    return records

