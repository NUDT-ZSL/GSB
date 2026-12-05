"""Boundary measurement, cause attribution and ground-truth scoring."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .curves import (
    analytic_interval_difference,
    parameter_contributions,
    tone_curve,
)

CAUSE_VIGNETTE = "vignette_residual"
CAUSE_CURVE = "curve_inconsistency"
CAUSE_ATTENUATION = "attenuation_mismatch"
CAUSE_NONE = "no_significant_seam"
CAUSE_UNRESOLVED = "unresolved_curve"


def _side_region(block: dict[str, Any], boundary: dict[str, Any],
                 corrected: np.ndarray, mapped: np.ndarray,
                 sample_width: int) -> tuple[np.ndarray, np.ndarray]:
    orientation = boundary["orientation"]
    coordinate = boundary["coordinate"]
    height, width = corrected.shape
    start = boundary["start"]
    end = boundary["end"]

    if orientation == "vertical":
        y0, y1 = sorted((int(start[1]), int(end[1])))
        y_slice = slice(max(0, y0), min(height, y1))
        if block["x1"] == coordinate:
            x_slice = slice(max(0, coordinate - sample_width), coordinate)
        elif block["x0"] == coordinate:
            x_slice = slice(coordinate, min(width, coordinate + sample_width))
        else:
            raise ValueError(
                f"block {block['block_id']} is not adjacent to x={coordinate}"
            )
    elif orientation == "horizontal":
        x0, x1 = sorted((int(start[0]), int(end[0])))
        x_slice = slice(max(0, x0), min(width, x1))
        if block["y1"] == coordinate:
            y_slice = slice(max(0, coordinate - sample_width), coordinate)
        elif block["y0"] == coordinate:
            y_slice = slice(coordinate, min(height, coordinate + sample_width))
        else:
            raise ValueError(
                f"block {block['block_id']} is not adjacent to y={coordinate}"
            )
    else:  # pragma: no cover - schema validation prevents this
        raise ValueError(f"unsupported orientation {orientation}")

    return corrected[y_slice, x_slice], mapped[y_slice, x_slice]


def measure_boundary(boundary: dict[str, Any],
                     blocks_by_id: dict[str, dict[str, Any]],
                     corrected_luma: np.ndarray,
                     mapped_luma: np.ndarray) -> dict[str, Any]:
    """Measure one shared boundary and decompose its signed brightness step."""
    block_a = blocks_by_id[boundary["block_a"]]
    block_b = blocks_by_id[boundary["block_b"]]
    params_a = block_a["curve"]
    params_b = block_b["curve"]
    sample_width = int(boundary["sample_width_px"])

    corrected_a, mapped_a = _side_region(
        block_a, boundary, corrected_luma, mapped_luma, sample_width
    )
    corrected_b, mapped_b = _side_region(
        block_b, boundary, corrected_luma, mapped_luma, sample_width
    )

    values_a = corrected_a.ravel().astype(np.float64)
    values_b = corrected_b.ravel().astype(np.float64)
    mapped_values_a = mapped_a.ravel().astype(np.float64)
    mapped_values_b = mapped_b.ravel().astype(np.float64)
    if values_a.size == 0 or values_b.size == 0:
        raise ValueError(f"boundary {boundary['boundary_id']} has empty samples")

    measured_delta = float(mapped_values_a.mean() - mapped_values_b.mean())
    flat_delta = float(values_a.mean() - values_b.mean())
    predicted_chain_delta = float(
        np.mean(tone_curve(values_a, params_a) - tone_curve(values_b, params_b))
    )
    common_values = 0.5 * (values_a + values_b)
    curve_common_delta = float(
        np.mean(tone_curve(common_values, params_a)
                - tone_curve(common_values, params_b))
    )
    input_contribution = float(measured_delta - curve_common_delta)
    contributions = parameter_contributions(common_values, params_a, params_b)

    low = max(float(np.quantile(values_a, 0.01)),
              float(np.quantile(values_b, 0.01)))
    high = min(float(np.quantile(values_a, 0.99)),
               float(np.quantile(values_b, 0.99)))
    if high <= low:
        low = float(min(values_a.min(), values_b.min()))
        high = float(max(values_a.max(), values_b.max()))
    analytic = analytic_interval_difference(low, high, params_a, params_b)

    threshold = float(boundary["threshold"])
    return {
        "boundary_id": boundary["boundary_id"],
        "block_a": boundary["block_a"],
        "block_b": boundary["block_b"],
        "orientation": boundary["orientation"],
        "coordinate": boundary["coordinate"],
        "length_px": int(boundary["length_px"]),
        "sample_width_px": sample_width,
        "sample_pixels_per_side": int(values_a.size),
        "flat_delta_a_minus_b": flat_delta,
        "mapped_delta_a_minus_b": measured_delta,
        "abs_mapped_delta": abs(measured_delta),
        "threshold": threshold,
        "flagged": bool(abs(measured_delta) >= threshold),
        "predicted_chain_delta": predicted_chain_delta,
        "chain_prediction_error": abs(measured_delta - predicted_chain_delta),
        "curve_common_delta_a_minus_b": curve_common_delta,
        "input_contribution_a_minus_b": input_contribution,
        "gamma_term_a_minus_b": contributions["gamma_term_a_minus_b"],
        "attenuation_term_a_minus_b": contributions["attenuation_term_a_minus_b"],
        "offset_term_a_minus_b": contributions["offset_term_a_minus_b"],
        "analytic_interval_low": analytic["interval_low"],
        "analytic_interval_high": analytic["interval_high"],
        "analytic_delta_mean_a_minus_b": analytic["grid_mean_delta_a_minus_b"],
        "analytic_delta_mid_a_minus_b": analytic["grid_mid_delta_a_minus_b"],
        "analytic_abs_mean": analytic["grid_abs_mean"],
        "analytic_max_abs": analytic["grid_max_abs"],
        "gamma_a": float(params_a.get("gamma", 1.0)),
        "gamma_b": float(params_b.get("gamma", 1.0)),
        "attenuation_a": float(params_a.get("attenuation", 0.0)),
        "attenuation_b": float(params_b.get("attenuation", 0.0)),
        "offset_a": float(params_a.get("offset", 0.0)),
        "offset_b": float(params_b.get("offset", 0.0)),
        "injected_cause": boundary.get("injected_cause", "unknown"),
    }


def _sign(value: float) -> int:
    if value > 1e-12:
        return 1
    if value < -1e-12:
        return -1
    return 0


def attribute_boundary(seam: dict[str, Any],
                      reference: dict[str, Any] | None = None) -> dict[str, Any]:
    """Infer the cause without reading the injected ground-truth label."""
    reference = reference or {}
    residual_threshold = float(reference.get("residual_flat_delta_threshold", 0.010))
    curve_negligible = float(reference.get("curve_negligible_delta_threshold", 0.008))
    param_epsilon = float(reference.get("curve_param_epsilon", 0.015))
    review_tolerance = float(reference.get("analytic_review_tolerance", 0.006))

    measured = float(seam["mapped_delta_a_minus_b"])
    flat = float(seam["flat_delta_a_minus_b"])
    curve_delta = float(seam["curve_common_delta_a_minus_b"])
    gamma_diff = abs(float(seam["gamma_a"]) - float(seam["gamma_b"]))
    attenuation_diff = abs(float(seam["attenuation_a"])
                           - float(seam["attenuation_b"]))
    gamma_term = abs(float(seam["gamma_term_a_minus_b"]))
    attenuation_term = abs(float(seam["attenuation_term_a_minus_b"]))

    if not seam["flagged"]:
        initial = CAUSE_NONE
        reason = (
            f"台阶幅度 {abs(measured):.4f} 低于阈值 {seam['threshold']:.4f}，"
            "不形成显著接缝。"
        )
    elif abs(flat) >= residual_threshold and abs(curve_delta) < curve_negligible:
        initial = CAUSE_VIGNETTE
        reason = (
            f"校正后未映射两侧亮度差 {flat:+.4f} 达到残差判据 "
            f"{residual_threshold:.4f}，而两侧曲线在共同亮度上的解析差仅 "
            f"{curve_delta:+.4f}（小于 {curve_negligible:.4f}），"
            "台阶由未被增益真值去除的暗角/侧向来光残差传播。"
        )
    elif gamma_diff > param_epsilon and gamma_term >= attenuation_term:
        initial = CAUSE_CURVE
        reason = (
            f"两侧 gamma 相差 {gamma_diff:.3f}，gamma 解析贡献均值 "
            f"{seam['gamma_term_a_minus_b']:+.4f} 占主导；"
            f"衰减项贡献 {seam['attenuation_term_a_minus_b']:+.4f}，"
            "判定为分块曲线形状不一致。"
        )
    elif attenuation_diff > param_epsilon:
        initial = CAUSE_ATTENUATION
        reason = (
            f"两侧 gamma 相同（差 {gamma_diff:.3f}），衰减参数相差 "
            f"{attenuation_diff:.3f}；衰减二次核解析贡献 "
            f"{seam['attenuation_term_a_minus_b']:+.4f} 主导曲线差，"
            "判定为衰减参数错配。"
        )
    elif gamma_diff > param_epsilon:
        initial = CAUSE_CURVE
        reason = f"gamma 参数差异 {gamma_diff:.3f} 超过 {param_epsilon:.3f}，判定曲线不一致。"
    elif abs(curve_delta) >= curve_negligible:
        initial = CAUSE_CURVE
        reason = f"曲线解析差 {curve_delta:+.4f} 显著，判定为曲线不一致。"
    else:
        initial = CAUSE_VIGNETTE
        reason = (
            f"映射台阶 {measured:+.4f} 主要来自校正后输入侧差异 "
            f"{flat:+.4f}，曲线差 {curve_delta:+.4f} 可忽略，判定暗角残差。"
        )

    analytic_delta = float(seam["analytic_delta_mean_a_minus_b"])
    sign_measured = _sign(measured)
    sign_analytic = _sign(analytic_delta if abs(analytic_delta) > 1e-12 else curve_delta)
    sign_consistent = sign_measured == sign_analytic or sign_analytic == 0
    curve_fit_error = abs(measured - curve_delta)
    explained_ratio = abs(curve_delta) / max(abs(measured), 1e-12)
    analytic_magnitude_error = abs(abs(measured) - abs(analytic_delta))

    if initial in {CAUSE_CURVE, CAUSE_ATTENUATION}:
        review_passed = (
            sign_consistent
            and curve_fit_error <= review_tolerance
            and explained_ratio >= 0.70
        )
        reviewed = initial if review_passed else CAUSE_UNRESOLVED
        review_basis = (
            f"共同亮度区间 [{seam['analytic_interval_low']:.4f}, "
            f"{seam['analytic_interval_high']:.4f}] 上，"
            f"257 点解析曲线差均值 {analytic_delta:+.4f}、中点差 "
            f"{seam['analytic_delta_mid_a_minus_b']:+.4f}；"
            f"配对共同亮度曲线差 {curve_delta:+.4f}，与实测 "
            f"{measured:+.4f} 的拟合误差 {curve_fit_error:.5f}；"
            f"符号一致={sign_consistent}，曲线解释比例={explained_ratio:.2%}。"
        )
    elif initial == CAUSE_VIGNETTE:
        review_passed = (
            abs(curve_delta) < curve_negligible
            and abs(flat) >= residual_threshold
        )
        reviewed = initial if review_passed else CAUSE_UNRESOLVED
        review_basis = (
            f"两侧曲线参数相同/解析曲线差 {curve_delta:+.6f}；"
            f"校正后边界亮度差 {flat:+.4f}，输入侧分解贡献 "
            f"{seam['input_contribution_a_minus_b']:+.4f}，"
            f"链预测误差 {seam['chain_prediction_error']:.2e}。"
        )
    else:
        review_passed = True
        reviewed = initial
        review_basis = "边界未超过接缝阈值，无需归因复核。"

    ground_truth = str(seam.get("injected_cause", "unknown"))
    evidence = f"初判：{initial}。依据：{reason} 解析复核：{review_basis}"
    return {
        "boundary_id": seam["boundary_id"],
        "block_a": seam["block_a"],
        "block_b": seam["block_b"],
        "initial_cause": initial,
        "reviewed_cause": reviewed,
        "ground_truth_cause": ground_truth,
        "initial_truth_match": initial == ground_truth,
        "review_truth_match": reviewed == ground_truth,
        "review_passed": bool(review_passed),
        "sign_consistent": bool(sign_consistent),
        "curve_fit_error": float(curve_fit_error),
        "analytic_magnitude_error": float(analytic_magnitude_error),
        "curve_explained_ratio": float(explained_ratio),
        "analytic_review_basis": review_basis,
        "classification_reason": reason,
        "evidence": evidence,
        "review_checks": {
            "method": "common_luminance_interval_analytic_curve_difference",
            "interval_low": seam["analytic_interval_low"],
            "interval_high": seam["analytic_interval_high"],
            "analytic_delta_mean": analytic_delta,
            "analytic_delta_mid": seam["analytic_delta_mid_a_minus_b"],
            "paired_common_curve_delta": curve_delta,
            "measured_delta": measured,
            "fit_error": curve_fit_error,
            "sign_consistent": sign_consistent,
            "review_passed": review_passed,
        },
    }


def score_attribution(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    initial_correct = sum(bool(row["initial_truth_match"]) for row in records)
    reviewed_correct = sum(bool(row["review_truth_match"]) for row in records)
    misclassified = [
        row["boundary_id"] for row in records if not row["review_truth_match"]
    ]
    initial_misclassified = [
        row["boundary_id"] for row in records if not row["initial_truth_match"]
    ]
    confusion: dict[str, dict[str, int]] = {}
    for row in records:
        truth = row["ground_truth_cause"]
        reviewed = row["reviewed_cause"]
        confusion.setdefault(truth, {})
        confusion[truth][reviewed] = confusion[truth].get(reviewed, 0) + 1
    return {
        "total_boundaries": total,
        "initial_correct": initial_correct,
        "initial_misclassified": total - initial_correct,
        "initial_accuracy": _ratio(initial_correct, total),
        "reviewed_correct": reviewed_correct,
        "reviewed_misclassified": total - reviewed_correct,
        "reviewed_accuracy": _ratio(reviewed_correct, total),
        "initial_misclassified_boundary_ids": initial_misclassified,
        "misclassified_boundary_ids": misclassified,
        "confusion_matrix_truth_to_reviewed": confusion,
        "score_basis": "boundaries[].injected_cause from deterministic fixture",
    }


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6) if denominator else 0.0


def finite_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default
