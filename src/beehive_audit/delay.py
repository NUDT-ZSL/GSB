"""逐帧归一化互相关与回声路径延迟搜索。

约定回声模型：near[t] = local[t] + g * far[t - d] + noise，d 为正延迟。
对每个分析帧，用同一 Hann 窗分别加权近端帧与各候选延迟的远端帧，
计算余弦归一化互相关 rho(d)，在允许搜索区间 [d_min, d_max] 内定位峰值。
峰值不可靠或峰落在允许范围之外时，delay_est 显式置空并给出状态原因，
绝不填充默认延迟。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import AuditConfig

STATUS_OK = "ok"
STATUS_NO_FAR = "no_far_energy"
STATUS_LOW_CONF = "low_confidence"
STATUS_OUT_OF_RANGE = "outside_search_range"


@dataclass
class DelayResult:
    delay_est: np.ndarray          # int64，无效帧为 -1（输出 CSV 时转为空）
    status: list[str]
    confidence: np.ndarray         # 允许域峰值归一化相关
    prominence: np.ndarray
    scan_peak_delay: np.ndarray    # 宽扫描（诊断）峰延迟
    scan_peak_conf: np.ndarray


def _correlation_profile(near_seg_w: np.ndarray, far_pad: np.ndarray, scan_offset: int,
                        s: int, lags: np.ndarray, win: np.ndarray) -> np.ndarray:
    """计算一帧对全部候选延迟的归一化互相关（向量化 gather + 矩阵乘）。"""
    wlen = win.shape[0]
    # far_pad = zeros(scan_max) + far + zeros(frame_len)，原 far 下标 i -> i + scan_max
    base = s + scan_offset - lags
    index = base[:, None] + np.arange(wlen, dtype=np.int64)[None, :]
    far_segments = far_pad[index]                 # (n_lags, W)
    far_w = far_segments * win[None, :]
    near_w = near_seg_w
    near_norm = float(np.sqrt(np.sum(near_w * near_w))) + 1e-12
    far_norm = np.sqrt(np.sum(far_w * far_w, axis=1)) + 1e-12
    rho = (far_w @ near_w) / (far_norm * near_norm)
    return rho


def estimate_delays(near: np.ndarray, far: np.ndarray, starts: np.ndarray,
                    window: np.ndarray, far_rms: np.ndarray,
                    cfg: AuditConfig) -> DelayResult:
    n_frames = starts.shape[0]
    wlen = cfg.frame_len
    scan_offset = cfg.delay_scan_max
    far_pad = np.concatenate([
        np.zeros(scan_offset, dtype=np.float64),
        far,
        np.zeros(wlen, dtype=np.float64),
    ])

    lags_wide = np.arange(0, cfg.delay_scan_max + 1, dtype=np.int64)
    allowed_mask = (lags_wide >= cfg.delay_search_min) & (lags_wide <= cfg.delay_search_max)
    allowed_positions = np.flatnonzero(allowed_mask)

    delay_est = np.full(n_frames, -1, dtype=np.int64)
    confidence = np.zeros(n_frames, dtype=np.float64)
    prominence = np.zeros(n_frames, dtype=np.float64)
    scan_peak_delay = np.full(n_frames, -1, dtype=np.int64)
    scan_peak_conf = np.zeros(n_frames, dtype=np.float64)
    status: list[str] = []

    for f, s in enumerate(starts):
        near_seg = near[int(s):int(s) + wlen]
        near_w = near_seg * window
        rho = _correlation_profile(near_w, far_pad, scan_offset, int(s), lags_wide, window)

        wide_arg = int(np.argmax(rho))
        wide_d = int(lags_wide[wide_arg])
        wide_rho = float(rho[wide_arg])
        scan_peak_delay[f] = wide_d
        scan_peak_conf[f] = wide_rho

        rho_allowed = rho[allowed_positions]
        local_arg = int(np.argmax(rho_allowed))
        global_arg = int(allowed_positions[local_arg])
        ok_d = int(lags_wide[global_arg])
        ok_rho = float(rho[global_arg])
        conf = ok_rho
        prom = float(ok_rho - np.median(rho_allowed))
        confidence[f] = conf
        prominence[f] = prom

        if far_rms[f] < cfg.far_rms_floor:
            status.append(STATUS_NO_FAR)
            continue

        wide_outside = wide_d < cfg.delay_search_min or wide_d > cfg.delay_search_max
        # 宽扫描在允许域外存在高置信、且显著优于允许域最优的峰：
        # 真实路径延迟落在搜索范围之外，本帧显式标记不可估计（不填充默认值）。
        if (wide_outside and wide_rho >= cfg.delay_conf_min
                and wide_rho >= ok_rho + cfg.delay_outside_margin):
            status.append(STATUS_OUT_OF_RANGE)
            continue
        if ok_rho < cfg.delay_conf_min or prom < cfg.delay_prominence_min:
            status.append(STATUS_LOW_CONF)
            continue

        delay_est[f] = ok_d
        status.append(STATUS_OK)

    return DelayResult(delay_est=delay_est, status=status, confidence=confidence,
                       prominence=prominence, scan_peak_delay=scan_peak_delay,
                       scan_peak_conf=scan_peak_conf)
