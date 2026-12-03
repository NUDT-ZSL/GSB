"""逐元素误差统计、分位分布与按块分组。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

QUANTILE_NAMES = ("p50", "p90", "p95", "p99", "p999", "max")
QUANTILE_VALUES = (0.50, 0.90, 0.95, 0.99, 0.999, 1.0)


@dataclass
class EdgeErrors:
    abs_err_re: np.ndarray
    abs_err_im: np.ndarray
    abs_err_complex: np.ndarray
    rel_err_complex: np.ndarray

    def distribution(self) -> dict[str, float]:
        return error_distribution(self.abs_err_complex)


def compute_edge_errors(
    ref_re: np.ndarray,
    ref_im: np.ndarray,
    approx_re: np.ndarray,
    approx_im: np.ndarray,
) -> EdgeErrors:
    """逐元素绝对误差与相对误差（复指数模长基准）。"""
    ref_re = np.asarray(ref_re, dtype=np.float64)
    ref_im = np.asarray(ref_im, dtype=np.float64)
    approx_re = np.asarray(approx_re, dtype=np.float64)
    approx_im = np.asarray(approx_im, dtype=np.float64)

    abs_err_re = np.abs(approx_re - ref_re)
    abs_err_im = np.abs(approx_im - ref_im)
    abs_err_complex = np.hypot(abs_err_re, abs_err_im)
    ref_magnitude = np.hypot(ref_re, ref_im)
    rel_err_complex = abs_err_complex / np.maximum(ref_magnitude, np.float64(1e-300))
    return EdgeErrors(
        abs_err_re=abs_err_re,
        abs_err_im=abs_err_im,
        abs_err_complex=abs_err_complex,
        rel_err_complex=rel_err_complex,
    )


def error_distribution(errors: np.ndarray) -> dict[str, float]:
    """最大值、均值与分位分布。"""
    values = np.asarray(errors, dtype=np.float64)
    if values.size == 0:
        return {name: 0.0 for name in ("mean", *QUANTILE_NAMES)}
    quantiles = np.quantile(values, QUANTILE_VALUES)
    dist: dict[str, float] = {"mean": float(np.mean(values))}
    for name, value in zip(QUANTILE_NAMES, quantiles):
        dist[name] = float(value)
    return dist


def cap_trigger_edge_ids(
    edge_ids: list[str],
    errors: np.ndarray,
    cap: float,
) -> list[str]:
    """返回复指数绝对误差严格超过误差上限的边编号（按原始边序）。"""
    mask = np.asarray(errors) > float(cap)
    return [edge_ids[i] for i in np.flatnonzero(mask).tolist()]


def block_metric_rows(
    edge_ids: list[str],
    block_ids: np.ndarray,
    errors: EdgeErrors,
    cap: float,
) -> list[dict[str, Any]]:
    """按块分组输出最大值、分位分布与触发上限的边编号。"""
    rows: list[dict[str, Any]] = []
    for block_id in sorted({int(b) for b in block_ids}):
        mask = block_ids == block_id
        block_err = errors.abs_err_complex[mask]
        block_rel = errors.rel_err_complex[mask]
        dist = error_distribution(block_err)
        trigger_ids = cap_trigger_edge_ids(
            [edge_ids[i] for i in np.flatnonzero(mask).tolist()],
            block_err,
            cap,
        )
        rows.append(
            {
                "block_id": int(block_id),
                "edge_count": int(mask.sum()),
                "mean_abs_err": dist["mean"],
                "max_abs_err": dist["max"],
                "p50_abs_err": dist["p50"],
                "p90_abs_err": dist["p90"],
                "p95_abs_err": dist["p95"],
                "p99_abs_err": dist["p99"],
                "p999_abs_err": dist["p999"],
                "max_rel_err": float(np.max(block_rel)) if block_rel.size else 0.0,
                "cap": float(cap),
                "cap_trigger_count": len(trigger_ids),
                "cap_trigger_edges": ";".join(trigger_ids),
            }
        )
    return rows


def distribution_to_jsonable(dist: dict[str, float]) -> dict[str, float]:
    return {key: float(value) for key, value in dist.items()}
