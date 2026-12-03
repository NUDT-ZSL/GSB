"""以节拍强度加权的节奏对齐可微目标。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .autodiff import Tape
from .config import AlignConfig
from .sample import Sample


@dataclass
class ObjectiveEval:
    loss: float
    grad_shift: np.ndarray
    grad_scale: np.ndarray
    grad_centered_shift: np.ndarray
    grad_centered_scale: np.ndarray
    per_segment_loss: np.ndarray
    per_segment_sqsum: np.ndarray
    per_segment_max_abs: np.ndarray
    frame_segments: np.ndarray
    aligned_times: np.ndarray
    selected_beat_index: np.ndarray
    selected_beat_times: np.ndarray
    residuals: np.ndarray
    weights: np.ndarray
    tied_at_boundary: bool
    tape: Tape


def frame_arrays(sample: Sample) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    frames = sample.frames
    frame_segments = frames[:, 0].astype(int)
    observed_times = frames[:, 3].copy()
    observed_centered = observed_times - observed_times.mean()
    return frame_segments, observed_times, observed_centered


def select_nearest_beats(
    aligned_times: np.ndarray, sample: Sample
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """独立前向最近点选择，供数值微分与报告复用。"""
    beat_times = sample.beat_times
    intensity = sample.beat_intensities
    valid = intensity > 0.0
    valid_idx = np.flatnonzero(valid)
    dist = (
        intensity[valid]
        * (aligned_times[:, None] - beat_times[valid][None, :]) ** 2
    )
    local_sel = np.argmin(dist, axis=1)
    selected = valid_idx[local_sel]
    selected_times = beat_times[selected]
    selected_w = intensity[selected]
    return selected, selected_times, selected_w, dist


def evaluate(
    sample: Sample,
    shift: np.ndarray,
    scale: np.ndarray,
    config: AlignConfig,
    keep_tape: bool = True,
) -> ObjectiveEval:
    """前向构图并反向求梯度。

    对齐时间映射采用居中重参数化：
    ``t = d_s + c_s * (t_obs - mean(t_obs))``，
    其中标准形式时移/缩放满足
    ``d = shift + scale * mean(t_obs)``、``c = scale``。
    """
    frame_segments, observed_times, centered = frame_arrays(sample)
    n_segments = len(sample.segments)
    obs_mean = float(observed_times.mean())
    shift = np.asarray(shift, dtype=np.float64)
    scale = np.asarray(scale, dtype=np.float64)

    # 由标准参数转换为居中参数（投影在优化器层完成，这里只做映射）
    centered_scale = scale.copy()
    centered_shift = shift + scale * obs_mean

    tape = Tape()
    d_node = tape.parameter(centered_shift, "centered_shift")
    c_node = tape.parameter(centered_scale, "centered_scale")
    obs_node = tape.constant(centered, "centered_observed_time")

    d_gather = tape.gather(d_node, frame_segments, "gather_shift")
    c_gather = tape.gather(c_node, frame_segments, "gather_scale")
    scaled = tape.mul(c_gather, obs_node, "scale_x_centered_time")
    aligned = tape.add(d_gather, scaled, "aligned_frame_time")

    nearest = tape.nearest_time(
        aligned,
        sample.beat_times,
        sample.beat_intensities,
        tie_break=config.tie_break,
        name="nearest_beat",
    )
    residual = tape.sub(aligned, nearest, "time_residual")
    sq = tape.square(residual, "squared_residual")

    selected_index = nearest.meta["selected_beat_index"]
    weights = sample.beat_intensities[selected_index]

    weighted_sq = tape.mul(
        sq,
        tape.constant(weights, "beat_intensity_weights"),
        "weighted_squared_residual",
    )

    counts = np.bincount(frame_segments, minlength=n_segments).astype(
        np.float64
    )
    per_segment_sqsum = np.zeros(n_segments)
    np.add.at(per_segment_sqsum, frame_segments, weights * sq.value)

    if config.segment_weight_norm == "sum":
        total_weights = np.ones_like(weights)
        loss_node = tape.weighted_sum(
            weighted_sq, np.ones_like(weights), "total_loss_sum"
        )
        per_segment_loss = per_segment_sqsum
    elif config.segment_weight_norm == "per_keyframe":
        total_weights = np.full_like(weights, 1.0 / weights.size)
        loss_node = tape.weighted_sum(
            weighted_sq, total_weights, "total_loss_per_keyframe"
        )
        per_segment_loss = per_segment_sqsum / counts
    elif config.segment_weight_norm == "segment_equal":
        total_weights = np.zeros_like(weights)
        for sid in range(n_segments):
            mask = frame_segments == sid
            total_weights[mask] = 1.0 / (n_segments * counts[sid])
        loss_node = tape.weighted_sum(
            weighted_sq, total_weights, "total_loss_segment_equal"
        )
        per_segment_loss = per_segment_sqsum / counts
    else:
        raise ValueError(
            f"未知片段权重归一方式: {config.segment_weight_norm}"
        )

    param_grads = tape.backward(loss_node)
    grad_centered_shift = param_grads["centered_shift"]
    grad_centered_scale = param_grads["centered_scale"]
    # 居中参数 -> 标准参数：d = shift + scale*mean，c = scale
    grad_shift = grad_centered_shift.copy()
    grad_scale = grad_centered_scale + grad_centered_shift * obs_mean

    residuals = residual.value
    per_segment_max_abs = np.zeros(n_segments)
    for sid in range(n_segments):
        mask = frame_segments == sid
        per_segment_max_abs[sid] = (
            np.max(np.abs(residuals[mask])) if mask.any() else 0.0
        )

    return ObjectiveEval(
        loss=float(loss_node.value[0]),
        grad_shift=grad_shift,
        grad_scale=grad_scale,
        grad_centered_shift=grad_centered_shift,
        grad_centered_scale=grad_centered_scale,
        per_segment_loss=per_segment_loss,
        per_segment_sqsum=per_segment_sqsum,
        per_segment_max_abs=per_segment_max_abs,
        frame_segments=frame_segments,
        aligned_times=aligned.value,
        selected_beat_index=selected_index,
        selected_beat_times=nearest.value,
        residuals=residuals,
        weights=weights,
        tied_at_boundary=nearest.meta["tied_at_boundary"],
        tape=tape if keep_tape else None,  # type: ignore[arg-type]
    )
