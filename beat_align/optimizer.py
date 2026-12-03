"""投影梯度下降：逐片段时移与时间缩放参数求解。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import AlignConfig
from .objective import frame_arrays
from .initialization import robust_initial_parameters
from .objective import ObjectiveEval, evaluate
from .sample import Sample


def project_scale(
    scale: np.ndarray, bounds: tuple[float, float]
) -> tuple[np.ndarray, np.ndarray]:
    """缩放越界投影到声明区间，返回投影后参数与被截断掩码。"""
    low, high = bounds
    clipped = np.clip(scale, low, high)
    hit = clipped != scale
    return clipped, hit


def initial_parameters(
    sample: Sample, config: AlignConfig
) -> tuple[np.ndarray, np.ndarray]:
    shift, scale, _ = robust_initial_parameters(sample, config)
    return shift, scale


@dataclass
class IterationRecord:
    iteration: int
    total_loss: float
    grad_norm_shift: float
    grad_norm_scale: float
    grad_norm_all: float
    grad_norm_centered_shift: float
    grad_norm_centered_scale: float
    step_norm_shift: float
    step_norm_scale: float
    projection_hit_count: int
    per_segment_loss: list[float]


@dataclass
class OptimizeResult:
    shift: np.ndarray
    scale: np.ndarray
    iterations: int
    stop_reason: str
    converged: bool
    history: list[IterationRecord] = field(default_factory=list)
    final_eval: ObjectiveEval | None = None

    def convergence_curve(self) -> dict:
        """可直接绘制的收敛曲线数据。"""
        return {
            "iteration": [h.iteration for h in self.history],
            "total_loss": [h.total_loss for h in self.history],
            "grad_norm_shift": [h.grad_norm_shift for h in self.history],
            "grad_norm_scale": [h.grad_norm_scale for h in self.history],
            "grad_norm_all": [h.grad_norm_all for h in self.history],
            "grad_norm_centered_shift": [
                h.grad_norm_centered_shift for h in self.history
            ],
            "grad_norm_centered_scale": [
                h.grad_norm_centered_scale for h in self.history
            ],
            "per_segment_loss": [h.per_segment_loss for h in self.history],
        }


def run_optimization(
    sample: Sample,
    config: AlignConfig,
    shift: np.ndarray | None = None,
    scale: np.ndarray | None = None,
    start_iteration: int = 0,
    max_iter: int | None = None,
) -> OptimizeResult:
    if shift is None or scale is None:
        shift, scale = initial_parameters(sample, config)
    shift = np.asarray(shift, dtype=np.float64).copy()
    scale = np.asarray(scale, dtype=np.float64).copy()
    scale, _ = project_scale(scale, config.scale_bounds)
    _, observed_times, _ = frame_arrays(sample)
    obs_mean = float(observed_times.mean())
    # 居中参数：t_aligned = d_centered + scale * (t_obs - mean)
    centered_shift = shift + scale * obs_mean

    cap = config.max_iter if max_iter is None else max_iter
    history: list[IterationRecord] = []
    stop_reason = "max_iter_reached"
    converged = False
    eval_now: ObjectiveEval | None = None
    iteration = start_iteration

    for step in range(cap):
        iteration = start_iteration + step
        standard_shift = centered_shift - scale * obs_mean
        eval_now = evaluate(
            sample, standard_shift, scale, config, keep_tape=False
        )

        step_centered_shift = (
            config.lr_shift * eval_now.grad_centered_shift
        )
        step_scale = config.lr_scale * eval_now.grad_centered_scale
        next_centered_shift = centered_shift - step_centered_shift
        next_scale = scale - step_scale
        next_scale, hit_mask = project_scale(
            next_scale, config.scale_bounds
        )
        next_shift = next_centered_shift - next_scale * obs_mean

        history.append(
            IterationRecord(
                iteration=iteration,
                total_loss=eval_now.loss,
                grad_norm_shift=float(
                    np.linalg.norm(eval_now.grad_shift)
                ),
                grad_norm_scale=float(
                    np.linalg.norm(eval_now.grad_scale)
                ),
                grad_norm_all=float(
                    np.linalg.norm(
                        np.concatenate(
                            [eval_now.grad_shift, eval_now.grad_scale]
                        )
                    )
                ),
                grad_norm_centered_shift=float(
                    np.linalg.norm(eval_now.grad_centered_shift)
                ),
                grad_norm_centered_scale=float(
                    np.linalg.norm(eval_now.grad_centered_scale)
                ),
                step_norm_shift=float(
                    np.linalg.norm(step_centered_shift)
                ),
                step_norm_scale=float(np.linalg.norm(step_scale)),
                projection_hit_count=int(np.count_nonzero(hit_mask)),
                per_segment_loss=[
                    float(v) for v in eval_now.per_segment_loss
                ],
            )
        )

        if eval_now.loss <= config.tol_objective:
            stop_reason = "objective_tol_reached"
            converged = True
            break

        update_norm = float(
            np.linalg.norm(
                np.concatenate(
                    [
                        next_centered_shift - centered_shift,
                        next_scale - scale,
                    ]
                )
            )
        )
        shift, scale = next_shift, next_scale
        centered_shift = next_centered_shift
        if update_norm <= config.tol_step:
            stop_reason = "step_tol_reached"
            converged = True
            break

    final_eval = evaluate(sample, shift, scale, config, keep_tape=True)
    return OptimizeResult(
        shift=shift,
        scale=scale,
        iterations=len(history),
        stop_reason=stop_reason,
        converged=converged,
        history=history,
        final_eval=final_eval,
    )
