"""逐帧频带能量账目、守恒校验、置信度与归因标签。

置信度不是音量指标，而是三个**一致性**信号的确定性组合：

* 谐波结构一致度（f0 覆盖、对数幅度滚降拟合 R²、匹配峰数）；
* 外推包络健康度（是否触发幅度钳制/斜率越界）；
* 高频增益合理性（重建高频能量 / 原始低频能量，相对绝对上限与
  本录音帧间稳健分布的异常程度）。

任何硬性归因标签都会把置信度压到低置信阈值以下，巡检员可逐帧回看
``confidence.csv`` 与 ``harmonic_peaks.csv`` / ``frame_mapping.csv``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import FrameConfig
from .reconstruct import ReconstructionResult
from .spectrum import spectral_centroid_hz


LABEL_TEXT: dict[str, str] = {
    "HARMONIC_STRUCTURE_INSUFFICIENT": "谐波结构不足：未估计到稳定 f0 或参与外推的谐波峰少于声明数量",
    "ENVELOPE_EXTRAPOLATION_OUT_OF_BOUNDS": "包络外推越界：高频谐波幅度触及外推边界或滚降斜率超出合理区间",
    "ENERGY_GAIN_ANOMALY": "能量增益异常：高频重建增益相对低频能量及本录音帧间分布显著偏高",
    "ACCOUNT_CONSERVATION_BREACH": "账目异常：重建后低频能量守恒偏差超过帧内能量预算阈值",
}


@dataclass
class Ledger:
    recording_id: str
    rows: list[dict[str, Any]]
    low_confidence_indices: list[int] = field(default_factory=list)
    account_anomaly_indices: list[int] = field(default_factory=list)
    label_counts: dict[str, int] = field(default_factory=dict)
    gain_median: float = 0.0
    gain_mad: float = 0.0
    confidence_threshold: float = 0.6
    anomaly_features: list[dict[str, Any]] = field(default_factory=list)


def _conf(cfg: FrameConfig, key: str, default: Any) -> Any:
    return cfg.confidence.get(key, default)


def compute_gain_distribution(gain: np.ndarray) -> tuple[float, float]:
    if gain.size == 0:
        return 0.0, 0.0
    median = float(np.median(gain))
    mad = float(np.median(np.abs(gain - median)))
    return median, mad


def narrowband_features(result: ReconstructionResult, index: int, cfg: FrameConfig) -> dict[str, Any]:
    model = result.frames[index].model
    spectrum = result.nb_spectra[index]
    tick = cfg.frequency_scale_hz
    top_peak = max(model.peaks, key=lambda p: p.amplitude) if model.peaks else None
    return {
        "recording_id": result.recording_id,
        "frame_index": index,
        "f0_hz": model.f0_hz,
        "low_band_mean_square": float(result.energy_low_orig[index]),
        "low_band_power_db": float(10.0 * np.log10(max(result.energy_low_orig[index], 1e-12))),
        "peak_count": len(model.peaks),
        "matched_harmonic_count": model.harmonic_match_count,
        "expected_low_order_count": model.expected_low_order_count,
        "spectral_centroid_hz": spectral_centroid_hz(spectrum, tick, 1, cfg.k_low_hi),
        "noise_floor_magnitude": model.noise_floor_magnitude,
        "top_peak_freq_hz": top_peak.freq_hz if top_peak else None,
        "top_peak_amplitude": top_peak.amplitude if top_peak else None,
        "rolloff_slope_db_per_khz": model.slope_db_per_khz,
        "conservation_dev_rel": float(result.conservation_dev_rel[index]),
        "budget_max_rel": float(cfg.energy_budget.get("low_conservation_max_rel", 0.02)),
    }


def build_ledger(result: ReconstructionResult, cfg: FrameConfig) -> Ledger:
    frame_count = len(result.frames)
    budget_max_rel = float(cfg.energy_budget.get("low_conservation_max_rel", 0.02))
    low_threshold = float(_conf(cfg, "low_threshold", 0.60))
    gain_ceiling = float(_conf(cfg, "gain_ratio_ceiling", 0.35))
    gain_floor = float(_conf(cfg, "gain_ratio_floor", 0.005))
    gain_z_max = float(_conf(cfg, "gain_outlier_z", 3.5))
    harmonic_min_score = float(_conf(cfg, "harmonic_score_min", 0.45))
    min_matched = int(cfg.harmonic.get("min_matched_harmonics", 3))

    gain_median, gain_mad = compute_gain_distribution(result.high_gain_ratio)
    log_gain = np.log10(np.maximum(result.high_gain_ratio, 1e-12))
    log_median = float(np.median(log_gain))
    log_mad = float(np.median(np.abs(log_gain - log_median)))
    # 增益跨数量级，在对数尺度做稳健离群；0.25 dex 下限避免近零分布把
    # 微小绝对波动放大成极端 z。
    log_scale = max(0.6745 * log_mad, 0.25)

    rows: list[dict[str, Any]] = []
    low_conf: list[int] = []
    anomalies: list[int] = []
    anomaly_features: list[dict[str, Any]] = []
    label_counts: dict[str, int] = {}

    for i, fr in enumerate(result.frames):
        model = fr.model
        gain = float(result.high_gain_ratio[i])
        dev = float(result.conservation_dev_rel[i])
        log_g = float(np.log10(max(gain, 1e-12)))
        robust_z = float((log_g - log_median) / log_scale)

        coverage = float(model.harmonic_coverage)
        fit_r2 = float(np.clip(model.fit_r2, 0.0, 1.0))
        # 强低阶谐波（前 12 阶，通常远高于检测底噪）的覆盖度最能反映
        # 谐波结构一致性；高阶弱峰漏检不应拉低结构分。
        strong_order_cap = 12
        strong_expected = min(strong_order_cap, max(1, model.expected_low_order_count))
        strong_matched = sum(
            1 for hp in model.harmonic_peaks if int(hp["harmonic_order"]) <= strong_order_cap
        )
        strong_coverage = strong_matched / strong_expected
        count_score = min(1.0, model.harmonic_match_count / 12.0)
        harmonic_score = float(
            np.clip(0.45 * fit_r2 + 0.30 * strong_coverage + 0.25 * count_score, 0.0, 1.0)
        )
        if model.f0_hz is None or model.harmonic_match_count < min_matched:
            harmonic_score = min(harmonic_score, 0.30)
        if harmonic_score < harmonic_min_score:
            harmonic_score = min(harmonic_score, 0.40)

        high_line_count = max(1, len(model.high_lines))
        clamp_fraction = model.envelope_clamp_count / high_line_count
        exponent_range = cfg.confidence.get("rolloff_exponent_range", [-4.0, 0.5])
        slope_oob = False
        if isinstance(exponent_range, (list, tuple)) and len(exponent_range) == 2:
            slope_oob = (
                model.rolloff_exponent < float(exponent_range[0])
                or model.rolloff_exponent > float(exponent_range[1])
            )
        envelope_score = 1.0
        envelope_score -= 0.5 * min(1.0, clamp_fraction)
        if slope_oob:
            envelope_score -= 0.3
        if model.envelope_out_of_bounds and model.envelope_clamp_count == 0 and not slope_oob:
            envelope_score -= 0.2
        envelope_score = float(np.clip(envelope_score, 0.0, 1.0))

        z_penalty = min(max(robust_z - 1.0, 0.0) / 3.0, 1.0)
        gain_score_z = 1.0 - z_penalty
        if gain <= gain_ceiling:
            gain_score_abs = 1.0
        else:
            gain_score_abs = float(
                np.clip(1.0 - (gain - gain_ceiling) / max(gain_ceiling * 2.0, 1e-9), 0.0, 1.0)
            )
        gain_score = float(min(gain_score_z, gain_score_abs))
        gain_anomaly = (gain >= gain_floor and robust_z > gain_z_max) or gain > gain_ceiling

        confidence = float(
            np.clip(harmonic_score * (0.5 + 0.5 * envelope_score) * (0.35 + 0.65 * gain_score), 0.0, 1.0)
        )

        labels: list[str] = []
        if model.f0_hz is None or model.harmonic_match_count < min_matched or harmonic_score < harmonic_min_score:
            labels.append("HARMONIC_STRUCTURE_INSUFFICIENT")
        if model.envelope_out_of_bounds or model.envelope_clamp_count > 0 or slope_oob:
            labels.append("ENVELOPE_EXTRAPOLATION_OUT_OF_BOUNDS")
        if gain_anomaly:
            labels.append("ENERGY_GAIN_ANOMALY")

        conservation_pass = abs(dev) <= budget_max_rel
        account_anomaly = not conservation_pass
        if account_anomaly:
            labels.append("ACCOUNT_CONSERVATION_BREACH")
            anomalies.append(i)
            anomaly_features.append(narrowband_features(result, i, cfg))

        is_low_conf = confidence < low_threshold or bool(labels) and any(
            label in labels
            for label in (
                "HARMONIC_STRUCTURE_INSUFFICIENT",
                "ENVELOPE_EXTRAPOLATION_OUT_OF_BOUNDS",
                "ENERGY_GAIN_ANOMALY",
                "ACCOUNT_CONSERVATION_BREACH",
            )
        )
        if confidence < low_threshold:
            is_low_conf = True
        if is_low_conf:
            low_conf.append(i)

        for label in labels:
            label_counts[label] = label_counts.get(label, 0) + 1

        rows.append(
            {
                "recording_id": result.recording_id,
                "frame_index": i,
                "start_sample": int(result.frames[i].model.frame_index * cfg.frame_shift),
                "start_time_s": round(i * cfg.frame_shift / 8000.0, 9),
                "e_low_orig_ms": result.energy_low_orig[i],
                "e_low_recon_ms": result.energy_low_recon[i],
                "e_high_recon_ms": result.energy_high_recon[i],
                "low_conservation_dev_rel": dev,
                "low_conservation_pass": conservation_pass,
                "budget_max_rel": budget_max_rel,
                "account_anomaly": account_anomaly,
                "high_gain_ratio": gain,
                "high_gain_db": float(result.high_gain_db[i]),
                "gain_robust_z": robust_z,
                "f0_hz": model.f0_hz if model.f0_hz is not None else "",
                "harmonic_match_count": model.harmonic_match_count,
                "harmonic_coverage": model.harmonic_coverage,
                "rolloff_fit_r2": model.fit_r2,
                "rolloff_exponent": model.rolloff_exponent,
                "rolloff_slope_db_per_khz": model.slope_db_per_khz,
                "mapping_ratio": model.mapping_ratio,
                "envelope_clamp_count": model.envelope_clamp_count,
                "harmonic_score": harmonic_score,
                "envelope_score": envelope_score,
                "gain_score": gain_score,
                "confidence": confidence,
                "confidence_threshold": low_threshold,
                "is_low_confidence": is_low_conf,
                "attribution_labels": ";".join(labels),
                "attribution_text": " | ".join(LABEL_TEXT.get(label, label) for label in labels),
            }
        )

    return Ledger(
        recording_id=result.recording_id,
        rows=rows,
        low_confidence_indices=low_conf,
        account_anomaly_indices=anomalies,
        label_counts=label_counts,
        gain_median=gain_median,
        gain_mad=gain_mad,
        confidence_threshold=low_threshold,
        anomaly_features=anomaly_features,
    )
