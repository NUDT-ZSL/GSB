"""可配置参数与容差阈值。"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Tuple


@dataclass
class PipelineConfig:
    """单样本处理链路参数与验收容差。"""

    size: int = 512
    master_seed: int = 20261205

    dc_exclude_bins: int = 4
    peak_top_k: int = 12
    peak_nms_radius: int = 5
    min_peak_amplitude_gray: float = 3.0

    notch_bandwidth_bins: float = 3.0
    harmonic_orders: Tuple[int, ...] = (1, 2)

    residual_tol_gray: float = 1.0
    residual_relative_tol: float = 0.05
    residual_fit_exclude_dilate: int = 2

    pixel_tol_gray: float = 8.0
    destripe_mse_tol: float = 2.0
    eval_mask_dilate: int = 2

    inpaint_patch: int = 11
    inpaint_stride: int = 4
    inpaint_search_radius: int = 72
    inpaint_chunk: int = 4096
    seam_worst_topn: int = 10

    seam_jump_mean_tol: float = 9.0
    seam_jump_ratio_tol: float = 1.7
    seam_jump_p95_tol: float = 24.0

    stat_mean_abs_tol: float = 2.0
    stat_std_rel_tol: float = 0.15
    stat_gradient_rel_tol: float = 0.25
    stat_skew_abs_tol: float = 0.6

    detect_period_rel_tol: float = 0.02
    detect_angle_tol_deg: float = 2.0

    incremental_float_tol: float = 1e-8
    incremental_change_eps: float = 0.05

    def to_dict(self) -> dict:
        data = asdict(self)
        data["harmonic_orders"] = list(self.harmonic_orders)
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "PipelineConfig":
        data = dict(data)
        if "harmonic_orders" in data and not isinstance(data["harmonic_orders"], tuple):
            data["harmonic_orders"] = tuple(data["harmonic_orders"])
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})


def angle_circular_error(detected: float, truth: float) -> float:
    """两个条纹线方向角（度，[0,180)）之间的最小夹角误差。"""
    diff = abs((detected - truth) % 180.0)
    return min(diff, 180.0 - diff)
