"""单次“粒度 x 块大小”量化路径执行器，供主运行、扫描与反事实归因共用。"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .analyze import error_report
from .engine import (
    integer_blocked_matmul,
    rank_scores,
    scores_from_integer_codes,
)
from .quant import compute_group_params, quantize_tensor, build_scale_groups


@dataclass
class ComboResult:
    combo_id: str
    granularity: str
    block_size: int
    calibration: dict[str, Any] | None
    scores: np.ndarray
    order: np.ndarray
    x_q: Any
    w_q: Any
    x_params: list[dict[str, Any]]
    w_params: list[dict[str, Any]]
    groups: list[dict[str, Any]]
    trace: dict[str, Any]
    metrics: dict[str, Any]
    scores_nosat: np.ndarray | None = None
    fp_scores: np.ndarray | None = None


def combo_id_for(granularity: str, block_size: int, tag: str | None = None) -> str:
    base = f"{granularity}_bs{block_size}"
    return f"{tag}_{base}" if tag else base


def compute_combo_metrics(scores: np.ndarray, order: np.ndarray,
                          fp_scores: np.ndarray | None, cfg: dict[str, Any],
                          events: list[dict[str, Any]]) -> dict[str, Any]:
    metrics: dict[str, Any] = {
        "granularity": None,
        "block_size": None,
        "saturation_events": int(len(events)),
        "saturation_truncation_real_max": float(
            max((e["truncation_real"] for e in events), default=0.0)),
        "saturation_truncation_real_sum": float(
            sum(e["truncation_real"] for e in events)),
    }
    if fp_scores is not None:
        rep = error_report(scores, fp_scores, float(cfg["score_tolerance"]),
                           cfg["_artifact_ids"], cfg["_type_ids"])
        from .engine import rank_positions
        order_fp = rank_scores(fp_scores)
        pos_q = rank_positions(order)
        pos_fp = rank_positions(order_fp)
        metrics.update({
            "max_abs_err": rep["global_max_abs_err"],
            "mean_abs_err": rep["global_mean_abs_err"],
            "rmse": rep["global_rmse"],
            "n_over_tol_elements": rep["n_over_tol_elements"],
            "n_artifacts_over_tol": rep["n_artifacts_over_tol"],
            "top1_agreement": float(np.mean(order[:, 0] == order_fp[:, 0])),
            "top1_mismatches": int(np.sum(order[:, 0] != order_fp[:, 0])),
            "rank_position_mae": float(np.mean(np.abs(pos_q - pos_fp))),
            "over_tol_elements": rep["over_tol_elements"],
            "per_artifact_error": rep["per_artifact"],
        })
    return metrics


def run_combo(
    cfg: dict[str, Any],
    X: np.ndarray,
    W: np.ndarray,
    blocks: list[dict[str, Any]],
    granularity: str,
    block_size: int,
    fp_scores: np.ndarray | None = None,
    calibration: dict[str, Any] | None = None,
    *,
    compute_nosat: bool = True,
    record_trace: bool = True,
    tag: str | None = None,
) -> ComboResult:
    """执行一条完整量化比对路径：参数 -> 量化 -> 整数分块乘 -> 反量化 -> 排序 -> 指标。"""
    bw = int(cfg["bit_width"])
    groups = build_scale_groups(granularity, blocks)
    x_params = compute_group_params(X, groups, bw, feature_axis=1, calibration=calibration)
    w_params = compute_group_params(W, groups, bw, feature_axis=0, calibration=calibration)

    x_q = quantize_tensor(X, x_params, feature_axis=1, tensor_name="X")
    w_q = quantize_tensor(W, w_params, feature_axis=0, tensor_name="W")
    events = x_q.events + w_q.events

    for g in groups:
        g["x_scale"] = next(p["scale"] for p in x_params if p["group_id"] == g["group_id"])
        g["w_scale"] = next(p["scale"] for p in w_params if p["group_id"] == g["group_id"])

    scores, trace = integer_blocked_matmul(
        x_q.codes, w_q.codes, groups, bw, int(block_size),
        int(cfg.get("artifact_batch_size", 24)), record_trace=record_trace)
    order = rank_scores(scores)
    metrics = compute_combo_metrics(scores, order, fp_scores, cfg, events)
    metrics["granularity"] = granularity
    metrics["block_size"] = int(block_size)
    metrics["n_scale_groups"] = len(groups)
    metrics["n_scale_pairs"] = 2 * len(groups)
    metrics["trace_stats"] = dict(trace["stats"])

    scores_nosat = None
    if compute_nosat:
        scores_nosat = scores_from_integer_codes(
            x_q.raw_codes, w_q.raw_codes, x_params, w_params, blocks,
            granularity, int(block_size), int(cfg.get("artifact_batch_size", 24)))

    return ComboResult(
        combo_id=combo_id_for(granularity, block_size, tag),
        granularity=granularity,
        block_size=int(block_size),
        calibration=calibration,
        scores=scores,
        order=order,
        x_q=x_q,
        w_q=w_q,
        x_params=x_params,
        w_params=w_params,
        groups=groups,
        trace=trace,
        metrics=metrics,
        scores_nosat=scores_nosat,
        fp_scores=fp_scores,
    )
