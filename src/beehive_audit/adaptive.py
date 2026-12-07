"""延迟对齐 + NLMS 自适应回声模型与双讲冻结/受控恢复。

- 对齐参考 x[t] = far[t - d_align]，d_align 取逐帧互相关有效估计；
  某帧延迟不可估计时保持上一有效路径延迟（仅用于滤波器对齐，
  逐帧延迟结果仍显式为空，不写默认值）。
- 滤波器为长度 nlms_len 的样本级 NLMS；每帧用当前系数计算整窗残差特征，
  并只对该帧新进入的 hop 个样本做一次更新，保证每个样本只参与一次自适应。
- 双讲帧冻结系数；冻结解除后用 recovery_frames 帧的缩小步长受控恢复。
"""
from __future__ import annotations

import numpy as np

from .config import STATE_DOUBLE, AuditConfig
from .delay import STATUS_OK

MODE_NORMAL = "update_normal"
MODE_RECOVERY = "update_recovery"
MODE_FROZEN = "frozen"


class NLMSPathModel:
    def __init__(self, cfg: AuditConfig):
        self.cfg = cfg
        self.h = np.zeros(cfg.nlms_len, dtype=np.float64)
        self.last_valid_delay: int | None = None
        self.recovery_remaining = 0
        pad_left = cfg.delay_scan_max + cfg.nlms_len + 2
        self.pad_offset = pad_left

    def align_delay(self, delay_est: int, status: str) -> tuple[int, bool]:
        """返回 (本帧对齐延迟, 是否为保持值)。"""
        if status == STATUS_OK and delay_est is not None and delay_est >= 0:
            self.last_valid_delay = int(delay_est)
            return self.last_valid_delay, False
        if self.last_valid_delay is not None:
            return self.last_valid_delay, True
        # 信号最开始的静默帧尚无有效延迟；仅作索引兜底，不进入延迟输出。
        return self.cfg.delay_search_min, True

    def regressor_matrix(self, far_pad: np.ndarray, start: int, d_align: int,
                         frame_len: int) -> np.ndarray:
        """X[t,k] = far[start+t-d_align-k]，形状 (frame_len, nlms_len)，越界补零。"""
        t_idx = np.arange(frame_len, dtype=np.int64)[:, None]
        k_idx = np.arange(self.cfg.nlms_len, dtype=np.int64)[None, :]
        index = start + t_idx - d_align - k_idx + self.pad_offset
        return far_pad[index]

    def residual_window(self, near_seg: np.ndarray, x_matrix: np.ndarray,
                         window: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """用当前系数计算帧窗残差，返回 (原始残差, 加窗残差, 加窗回声估计)。"""
        echo_est = x_matrix @ self.h
        residual = near_seg - echo_est
        return residual, residual * window, echo_est * window

    def adapt_block(self, near_seg: np.ndarray, x_matrix: np.ndarray,
                    hop: int, mu: float) -> None:
        """对帧起始的 hop 个新样本做样本级 NLMS 更新（每个样本一次）。"""
        eps = self.cfg.nlms_eps
        for i in range(hop):
            regressor = x_matrix[i]
            err = near_seg[i] - float(regressor @ self.h)
            denom = float(regressor @ regressor) + eps
            self.h += (mu * err / denom) * regressor

    def control_adaptation(self, hyst_state: str) -> tuple[str, float]:
        """根据滞后状态决定本帧更新模式与有效步长。"""
        if hyst_state == STATE_DOUBLE:
            self.recovery_remaining = 0
            return MODE_FROZEN, 0.0
        if self.recovery_remaining > 0:
            self.recovery_remaining -= 1
            return MODE_RECOVERY, self.cfg.nlms_mu * self.cfg.recovery_mu_factor
        return MODE_NORMAL, self.cfg.nlms_mu

    def arm_recovery(self) -> None:
        """双讲冻结结束、进入下一非双讲帧时调用。"""
        self.recovery_remaining = self.cfg.recovery_frames

    def coupling_estimate(self) -> tuple[float, float]:
        """对齐后主路径抽头 h[0] 即耦合强度估计；同时给出系数范数。"""
        return float(self.h[0]), float(np.linalg.norm(self.h))

    def coefficient_snapshot(self) -> list[float]:
        return [float(v) for v in self.h]


def build_far_padding(far: np.ndarray, cfg: AuditConfig) -> np.ndarray:
    """供 regressor_matrix gather 的双侧零填充远端。"""
    left = cfg.delay_scan_max + cfg.nlms_len + 2
    right = cfg.frame_len + cfg.nlms_len + 2
    return np.concatenate([np.zeros(left, dtype=np.float64), far,
                           np.zeros(right, dtype=np.float64)])
