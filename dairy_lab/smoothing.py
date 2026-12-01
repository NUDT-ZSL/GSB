"""把批号采样曲线平滑为固定基函数型表示。

所有批号共用 :func:`dairy_lab.config.bspline_knots` 给出的固定基函数组，
在各自原始采样时刻上做最小二乘；函数值统一在
:func:`dairy_lab.config.eval_time_grid` 上复算。边界采用夹紧节点
（端点重复 degree+1 次），所有批号边界处理完全一致，结果与处理顺序无关。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import config as C
from .bspline import eval_bspline, fit_bspline


@dataclass
class SmoothCurve:
    batch_id: str
    knots: list[float]
    degree: int
    basis_type: str
    coefficients: np.ndarray
    eval_t: np.ndarray
    eval_y: np.ndarray
    raw_t: np.ndarray
    raw_y: np.ndarray
    residual_rmse: float

    def evaluate(self, t: np.ndarray) -> np.ndarray:
        return eval_bspline(t, self.knots, self.coefficients, self.degree)

    def to_archive_dict(self) -> dict:
        return {
            "basis_type": self.basis_type,
            "degree": self.degree,
            "knots_min": [float(k) for k in self.knots],
            "n_coefficients": int(self.coefficients.shape[0]),
            "coefficients": [float(v) for v in self.coefficients],
            "eval_grid": {
                "start_min": float(self.eval_t[0]),
                "stop_min": float(self.eval_t[-1]),
                "step_min": float(self.eval_t[1] - self.eval_t[0]),
                "n": int(self.eval_t.shape[0]),
            },
            "smooth_response_ru": [float(v) for v in self.eval_y],
            "raw_time_min": [float(v) for v in self.raw_t],
            "raw_response_ru": [float(v) for v in self.raw_y],
            "fit_residual_rmse_ru": float(self.residual_rmse),
            "recompute": "y(t) = sum_k coef_k * N_{k,3}(t; knots)，基函数见 dairy_lab.bspline.bspline_design",
        }


def smooth_curve(
    batch_id: str,
    raw_t: np.ndarray,
    raw_y: np.ndarray,
    knots: list[float] | None = None,
    eval_t: np.ndarray | None = None,
) -> SmoothCurve:
    """对单条采样曲线做固定基组最小二乘平滑并在统一网格上复算。"""
    knots = list(C.bspline_knots() if knots is None else knots)
    eval_t = C.eval_time_grid() if eval_t is None else np.asarray(eval_t, dtype=float)
    raw_t = np.asarray(raw_t, dtype=float)
    raw_y = np.asarray(raw_y, dtype=float)

    coef, design = fit_bspline(raw_t, raw_y, knots, C.BSPLINE_DEGREE)
    fitted_raw = design @ coef
    residual_rmse = float(np.sqrt(np.mean((raw_y - fitted_raw) ** 2)))
    eval_y = eval_bspline(eval_t, knots, coef, C.BSPLINE_DEGREE)

    return SmoothCurve(
        batch_id=batch_id,
        knots=knots,
        degree=C.BSPLINE_DEGREE,
        basis_type=C.BASIS_TYPE,
        coefficients=coef,
        eval_t=eval_t,
        eval_y=eval_y,
        raw_t=raw_t,
        raw_y=raw_y,
        residual_rmse=residual_rmse,
    )
