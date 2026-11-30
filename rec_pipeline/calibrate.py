"""独立校准集上的保序回归 (Pool Adjacent Violators, PAV)。

仅在校准段拟合, 评估段只做变换, 杜绝标签泄漏。
PAV 输出块内常量、块间单调非降的阶梯函数; 同分值用块常数预测。

Brier 保证: 在校准集上, 保序回归是原始分值的单调函数族中
平方损失的最优解, 因此 Brier(校准后) <= Brier(校准前)。
代码同时在评估段报告对照值 (独立集上通常下降, 但不做数学保证)。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .errors import ErrorCode, PipelineError


def brier_score(y: np.ndarray, p: np.ndarray) -> float:
    y = np.asarray(y, dtype=float)
    p = np.asarray(p, dtype=float)
    return float(np.mean((p - y) ** 2))


@dataclass
class IsotonicCalibrator:
    block_upper_bounds: np.ndarray  # 每个块的最大原始分值
    block_values: np.ndarray  # 块常数 (块内标签均值)
    n_samples: int

    def predict(self, raw: np.ndarray) -> np.ndarray:
        raw = np.asarray(raw, dtype=float)
        # searchsorted: 第一个 upper_bound >= raw 的块
        idx = np.searchsorted(self.block_upper_bounds, raw, side="left")
        idx = np.clip(idx, 0, len(self.block_values) - 1)
        return self.block_values[idx]

    def is_monotonic(self) -> bool:
        return bool(np.all(np.diff(self.block_values) >= -1e-15))

    def to_artifact(self) -> dict:
        return {
            "block_upper_bounds": self.block_upper_bounds.tolist(),
            "block_values": self.block_values.tolist(),
            "n_samples": self.n_samples,
        }

    @classmethod
    def from_artifact(cls, art: dict) -> "IsotonicCalibrator":
        return cls(
            block_upper_bounds=np.asarray(art["block_upper_bounds"], dtype=float),
            block_values=np.asarray(art["block_values"], dtype=float),
            n_samples=int(art["n_samples"]),
        )


def fit_pav(raw: np.ndarray, y: np.ndarray) -> IsotonicCalibrator:
    raw = np.asarray(raw, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(raw) == 0:
        raise PipelineError(ErrorCode.E_SPLIT_TOO_SMALL, "校准集为空, 无法拟合 PAV")

    order = np.argsort(raw, kind="mergesort")
    sorted_raw = raw[order]
    sorted_y = y[order]

    # 每个块: (累计标签和, 样本数, 块内最大原始分值)
    sums: list[float] = []
    counts: list[int] = []
    uppers: list[float] = []
    for r, label in zip(sorted_raw, sorted_y):
        sums.append(float(label))
        counts.append(1)
        uppers.append(float(r))
        # 合并违反单调约束的相邻块
        while len(sums) >= 2 and (sums[-1] / counts[-1]) < (
            sums[-2] / counts[-2]
        ) - 1e-15:
            sums[-2] += sums[-1]
            counts[-2] += counts[-1]
            uppers[-2] = uppers[-1]
            sums.pop()
            counts.pop()
            uppers.pop()

    values = np.array([s / c for s, c in zip(sums, counts)], dtype=float)
    bounds = np.array(uppers, dtype=float)
    return IsotonicCalibrator(
        block_upper_bounds=bounds,
        block_values=values,
        n_samples=len(raw),
    )


def calibration_report(
    *,
    calib_raw: np.ndarray,
    calib_y: np.ndarray,
    eval_raw: np.ndarray,
    eval_y: np.ndarray,
    n_bins: int,
) -> dict:
    calibrator = fit_pav(calib_raw, calib_y)
    calib_cal = calibrator.predict(calib_raw)
    eval_cal = calibrator.predict(eval_raw)

    calib_before = brier_score(calib_y, calib_raw)
    calib_after = brier_score(calib_y, calib_cal)
    eval_before = brier_score(eval_y, eval_raw)
    eval_after = brier_score(eval_y, eval_cal)

    # 评估段逐样本对照表 (控制规模, 最多导出全部; 小样本场景直接全量)
    comparison = [
        {
            "raw_prob": float(r),
            "calibrated_prob": float(c),
            "label": int(label),
        }
        for r, c, label in zip(eval_raw, eval_cal, eval_y)
    ]

    # 校准曲线 (可靠性曲线): 按原始概率分桶
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    curve = []
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (eval_raw >= lo) & (eval_raw < hi if b < n_bins - 1 else eval_raw <= hi)
        if mask.sum() == 0:
            curve.append(
                {"bin": b, "range": [lo, hi], "count": 0,
                 "mean_raw": None, "mean_calibrated": None, "observed_rate": None}
            )
            continue
        curve.append(
            {
                "bin": b,
                "range": [float(lo), float(hi)],
                "count": int(mask.sum()),
                "mean_raw": float(eval_raw[mask].mean()),
                "mean_calibrated": float(eval_cal[mask].mean()),
                "observed_rate": float(eval_y[mask].mean()),
            }
        )

    return {
        "calibrator": calibrator,
        "monotonic": calibrator.is_monotonic(),
        "n_blocks": len(calibrator.block_values),
        "brier": {
            "calib_before": calib_before,
            "calib_after": calib_after,
            "calib_improved_or_equal": calib_after <= calib_before + 1e-12,
            "eval_before": eval_before,
            "eval_after": eval_after,
            "eval_delta": eval_after - eval_before,
            "note": "PAV 在拟合所用校准集上数学保证 Brier 不升高; 评估段为独立集对照",
        },
        "comparison_table": comparison,
        "reliability_curve": curve,
    }
