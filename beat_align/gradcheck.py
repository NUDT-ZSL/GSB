"""独立一维中心差分梯度核对。

数值梯度只调用目标函数的纯前向路径（重新选最近节拍并重算标量损失），
不读取自动微分磁带，因此与解析梯度来源相互独立。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import AlignConfig
from .objective import evaluate
from .sample import Sample


@dataclass
class GradCheckItem:
    param_path: str
    segment_id: int
    analytic: float
    numeric: float
    abs_diff: float
    rel_diff: float
    passed: bool
    selector_tied: bool


@dataclass
class GradCheckReport:
    status: str
    rel_tol: float
    epsilon: float
    items: list[GradCheckItem]
    failed_paths: list[str]

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "rel_tol": self.rel_tol,
            "epsilon": self.epsilon,
            "failed_paths": self.failed_paths,
            "items": [item.__dict__.copy() for item in self.items],
        }


def _scalar_loss(
    sample: Sample,
    shift: np.ndarray,
    scale: np.ndarray,
    config: AlignConfig,
) -> float:
    return float(
        evaluate(
            sample, shift, scale, config, keep_tape=False
        ).loss
    )


def numerical_gradient(
    sample: Sample,
    shift: np.ndarray,
    scale: np.ndarray,
    config: AlignConfig,
    param: str,
    index: int,
    epsilon: float,
) -> tuple[float, bool]:
    """对单个参数路径施加中心差分，返回数值梯度与等距边界标记。"""
    shift_plus = shift.copy()
    shift_minus = shift.copy()
    scale_plus = scale.copy()
    scale_minus = scale.copy()
    if param == "shift":
        shift_plus[index] += epsilon
        shift_minus[index] -= epsilon
    elif param == "scale":
        scale_plus[index] += epsilon
        scale_minus[index] -= epsilon
    else:
        raise ValueError(f"未知参数: {param}")

    eval_plus = evaluate(
        sample, shift_plus, scale_plus, config, keep_tape=False
    )
    eval_minus = evaluate(
        sample, shift_minus, scale_minus, config, keep_tape=False
    )
    numeric = (
        eval_plus.loss - eval_minus.loss
    ) / (2.0 * epsilon)
    tied = bool(
        eval_plus.tied_at_boundary
        or eval_minus.tied_at_boundary
    )
    return float(numeric), tied


def gradient_check(
    sample: Sample,
    shift: np.ndarray,
    scale: np.ndarray,
    config: AlignConfig,
) -> GradCheckReport:
    analytic = evaluate(sample, shift, scale, config, keep_tape=False)
    n_segments = len(sample.segments)
    items: list[GradCheckItem] = []
    failed_paths: list[str] = []

    for raw_sid in config.gradcheck_segments:
        sid = raw_sid if raw_sid >= 0 else n_segments + raw_sid
        for param in ("shift", "scale"):
            path = f"segments[{sid}].{param}"
            numeric, tied = numerical_gradient(
                sample,
                shift,
                scale,
                config,
                param,
                sid,
                config.gradcheck_eps,
            )
            analytic_value = float(
                analytic.grad_shift[sid]
                if param == "shift"
                else analytic.grad_scale[sid]
            )
            abs_diff = abs(analytic_value - numeric)
            denom = max(abs(analytic_value), abs(numeric), 1e-12)
            rel_diff = abs_diff / denom
            # 解析与数值梯度同时落在绝对容差内视为通过（收敛点近零梯度）
            passed = bool(
                rel_diff <= config.gradcheck_rel_tol
                or (
                    abs(analytic_value) <= config.gradcheck_abs_tol
                    and abs(numeric) <= config.gradcheck_abs_tol
                )
            )
            items.append(
                GradCheckItem(
                    param_path=path,
                    segment_id=sid,
                    analytic=analytic_value,
                    numeric=numeric,
                    abs_diff=abs_diff,
                    rel_diff=rel_diff,
                    passed=passed,
                    selector_tied=tied,
                )
            )
            if not passed:
                failed_paths.append(path)

    status = "OK" if not failed_paths else "E_GRAD"
    return GradCheckReport(
        status=status,
        rel_tol=config.gradcheck_rel_tol,
        epsilon=config.gradcheck_eps,
        items=items,
        failed_paths=failed_paths,
    )
