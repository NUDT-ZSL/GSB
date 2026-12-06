"""分离前后信噪比、峰参数漂移与重测建议判定。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .curve_sep import infer_fs, robust_noise_sigma
from .peaks import PeakRecord, match_peaks, smooth_signal


@dataclass
class ChannelQuality:
    channel: str
    snr_pre_db: float
    snr_post_db: float
    snr_gain_db: float
    n_peaks_pre: int
    n_peaks_post: int
    max_pos_drift_s: float
    max_height_drift_ratio: float
    matched_pairs: int
    unmatched_pre: int
    unmatched_post: int
    interference_ratio: float
    needs_retest: bool
    reason_codes: list[str] = field(default_factory=list)
    reason_details: list[str] = field(default_factory=list)
    drift_rows: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "snr_pre_db": self.snr_pre_db,
            "snr_post_db": self.snr_post_db,
            "snr_gain_db": self.snr_gain_db,
            "n_peaks_pre": self.n_peaks_pre,
            "n_peaks_post": self.n_peaks_post,
            "max_pos_drift_s": self.max_pos_drift_s,
            "max_height_drift_ratio": self.max_height_drift_ratio,
            "matched_pairs": self.matched_pairs,
            "unmatched_pre": self.unmatched_pre,
            "unmatched_post": self.unmatched_post,
            "interference_ratio": self.interference_ratio,
            "needs_retest": self.needs_retest,
            "reason_codes": ";".join(self.reason_codes),
            "reason_details": " | ".join(self.reason_details),
            "drift_rows": self.drift_rows,
        }


def curve_snr_db(t: np.ndarray, y: np.ndarray,
                 peak_smooth_window_s: float = 0.24) -> tuple[float, float]:
    """返回 ``(SNR_dB, 信号峰幅)``。

    信号幅 = 轻平滑曲线相对稳健基线的最大峰高；
    噪声 = 曲线相对 2s 宽窗趋势的残差 RMS（尖峰/毛刺会如实抬升分离前噪声）。
    """

    fs = infer_fs(t)
    y_smooth = smooth_signal(y, fs, peak_smooth_window_s, 3)
    baseline = float(np.median(y_smooth))
    signal_amplitude = float(np.max(y_smooth) - baseline)
    noise_rms = robust_noise_sigma(y, t, trend_window_s=2.0)
    snr = 20.0 * np.log10(max(signal_amplitude, 1e-9) / max(noise_rms, 1e-9))
    return float(snr), signal_amplitude


def evaluate_channel(
    channel: str,
    t: np.ndarray,
    y_raw: np.ndarray,
    y_separated: np.ndarray,
    pre_peaks: list[PeakRecord],
    post_peaks: list[PeakRecord],
    interference_ratio: float,
    quality_cfg: dict[str, Any],
    peaks_cfg: dict[str, Any],
    snr_pre_curve: np.ndarray | None = None,
    snr_post_curve: np.ndarray | None = None,
) -> ChannelQuality:
    snr_pre, _ = curve_snr_db(t, y_raw if snr_pre_curve is None else snr_pre_curve)
    snr_post, _ = curve_snr_db(t, y_separated if snr_post_curve is None else snr_post_curve)
    snr_gain = snr_post - snr_pre

    matches = match_peaks(pre_peaks, post_peaks, float(peaks_cfg.get("match_tolerance_s", 1.2)))
    drift_rows: list[dict[str, Any]] = []
    pos_drifts: list[float] = []
    height_drifts: list[float] = []
    unmatched_pre = 0
    unmatched_post = 0
    for match in matches:
        pre_record = match["pre"]
        post_record = match["post"]
        if pre_record is None and post_record is not None:
            unmatched_post += 1
            drift_rows.append({
                "kind": "post_only",
                "pre_time_s": "", "post_time_s": round(post_record.time_s, 6),
                "pre_height": "", "post_height": round(post_record.height, 6),
                "pos_drift_s": "", "height_drift_ratio": "",
            })
        elif post_record is None and pre_record is not None:
            unmatched_pre += 1
            drift_rows.append({
                "kind": "pre_only",
                "pre_time_s": round(pre_record.time_s, 6), "post_time_s": "",
                "pre_height": round(pre_record.height, 6), "post_height": "",
                "pos_drift_s": "", "height_drift_ratio": "",
            })
        elif pre_record is not None and post_record is not None:
            pos_drift = abs(post_record.time_s - pre_record.time_s)
            height_drift = abs(post_record.height - pre_record.height) / max(pre_record.height, 1e-9)
            pos_drifts.append(pos_drift)
            height_drifts.append(height_drift)
            drift_rows.append({
                "kind": "matched",
                "pre_time_s": round(pre_record.time_s, 6),
                "post_time_s": round(post_record.time_s, 6),
                "pre_height": round(pre_record.height, 6),
                "post_height": round(post_record.height, 6),
                "pos_drift_s": round(pos_drift, 6),
                "height_drift_ratio": round(height_drift, 6),
            })

    max_pos_drift = max(pos_drifts) if pos_drifts else 0.0
    max_height_drift = max(height_drifts) if height_drifts else 0.0
    reasons: list[str] = []
    details: list[str] = []

    def flag(code: str, message: str) -> None:
        reasons.append(code)
        details.append(f"{code}: {message}")

    if len(post_peaks) == 0:
        flag("NO_READABLE_PEAK", "分离后未检出满足显著性门限的成分峰，曲线无可读谱峰")
    if snr_gain < float(quality_cfg.get("snr_gain_min_db", 2.0)):
        flag("SEPARATION_GAIN_LOW",
             f"分离后 SNR 改善 {snr_gain:.2f} dB 低于阈值 "
             f"{quality_cfg.get('snr_gain_min_db', 2.0)} dB，分离收益不足")
    if snr_post < float(quality_cfg.get("snr_post_min_db", 12.0)):
        flag("SNR_POST_LOW",
             f"分离后 SNR {snr_post:.2f} dB 低于最低可读阈值 "
             f"{quality_cfg.get('snr_post_min_db', 12.0)} dB")
    if max_pos_drift > float(quality_cfg.get("peak_pos_drift_max_s", 0.35)):
        flag("PEAK_POSITION_DRIFT",
             f"匹配峰最大保留时间漂移 {max_pos_drift:.3f} s 超过容差 "
             f"{quality_cfg.get('peak_pos_drift_max_s', 0.35)} s")
    if max_height_drift > float(quality_cfg.get("peak_height_drift_max", 0.20)):
        flag("PEAK_HEIGHT_DISTORTION",
             f"匹配峰最大峰高相对漂移 {max_height_drift:.1%} 超过容差 "
             f"{quality_cfg.get('peak_height_drift_max', 0.20):.0%}")
    # 分离后新出现的峰可能是分离揭示的紧邻峰（如双峰），属于分析员需查看的
    # 漂移信息而非自动重测理由；计数与漂移表在报告中展示。
    if unmatched_pre > int(quality_cfg.get("max_unmatched_pre_peaks", 6)):
        flag("EXCESSIVE_RAW_PEAKS",
             f"分离前 {len(pre_peaks)} 个峰中 {unmatched_pre} 个在分离后消失，"
             f"疑似大量干扰峰，建议重测核查")

    return ChannelQuality(
        channel=channel,
        snr_pre_db=float(snr_pre),
        snr_post_db=float(snr_post),
        snr_gain_db=float(snr_gain),
        n_peaks_pre=len(pre_peaks),
        n_peaks_post=len(post_peaks),
        max_pos_drift_s=float(max_pos_drift),
        max_height_drift_ratio=float(max_height_drift),
        matched_pairs=len(pos_drifts),
        unmatched_pre=unmatched_pre,
        unmatched_post=unmatched_post,
        interference_ratio=float(interference_ratio),
        needs_retest=bool(reasons),
        reason_codes=reasons,
        reason_details=details,
        drift_rows=drift_rows,
    )
