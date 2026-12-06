"""以同步宽带参考录音为真值的逐帧误差报告与原因分类。

所有指标都在同一 WB 帧网格、同一窗口下计算：

* 谱失真 ``sd_db``：评估频带内逐 bin 对数功率比的均方根（LSD 口径）；
* 频带能量差 ``d_low_db / d_high_db``：重建相对参考的均方功率 dB 差；
* 超差帧二分类：
  - ``REFERENCE_BAND_MISSING``：参考录音在待重建高频带本身能量极低
    （``ref_high_low_ratio_db`` 低于配置阈值），属于“宽带真值缺失”；
  - ``RECON_STRATEGY_FAILURE``：参考频带能量正常但重建指标超差，
    属于重建策略问题。

两类结论都携带可区分的判据字段与阈值来源，并给出对应帧清单。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import FrameConfig, RecordingPlan
from .framing import extract_frames, get_window
from .reconstruct import ReconstructionResult, high_bin_range
from .spectrum import band_mean_square, rfft_spectrum

REFERENCE_BAND_MISSING = "REFERENCE_BAND_MISSING"
RECON_STRATEGY_FAILURE = "RECON_STRATEGY_FAILURE"


@dataclass
class ReferenceReport:
    recording_id: str
    has_reference: bool
    rows: list[dict[str, Any]] = field(default_factory=list)
    error_indices: list[int] = field(default_factory=list)
    reference_band_absent_indices: list[int] = field(default_factory=list)
    missing_frame_indices: list[int] = field(default_factory=list)
    failure_frame_indices: list[int] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)


def _ref_cfg(cfg: FrameConfig, key: str, default: Any) -> Any:
    return cfg.reference.get(key, default)


def _lsd_db(spec_rec: np.ndarray, spec_ref: np.ndarray, k_lo: int, k_hi: int) -> float:
    return _lsd_db_floored(spec_rec, spec_ref, k_lo, k_hi, floor_db=-55.0)


def _lsd_db_floored(
    spec_rec: np.ndarray,
    spec_ref: np.ndarray,
    k_lo: int,
    k_hi: int,
    floor_db: float = -55.0,
) -> float:
    """对数谱距离（LSD），按帧内峰值做动态范围地板钳制。

    对两谱幅度统一钳到 ``peak * 10^(floor_db/20)``，避免双方都接近
    静默的 bin 因浮点/噪声底差异产生无意义的超大对数误差。
    """
    idx = np.arange(k_lo, k_hi + 1)
    mag_rec = np.abs(spec_rec[idx])
    mag_ref = np.abs(spec_ref[idx])
    peak = max(float(mag_rec.max()), float(mag_ref.max()), 1e-12)
    mag_floor = peak * (10.0 ** (float(floor_db) / 20.0))
    mag_rec = np.maximum(mag_rec, mag_floor)
    mag_ref = np.maximum(mag_ref, mag_floor)
    log_ratio = 20.0 * np.log10(mag_rec / mag_ref)
    return float(np.sqrt(np.mean(log_ratio ** 2)))


def compare_with_reference(
    result: ReconstructionResult,
    plan: RecordingPlan,
    cfg: FrameConfig,
    reference_samples: np.ndarray | None,
) -> ReferenceReport:
    report = ReferenceReport(recording_id=result.recording_id, has_reference=reference_samples is not None)
    if reference_samples is None or plan.reference_path is None:
        report.summary = {"has_reference": False, "note": "清单未提供 reference_path，跳过参考对照"}
        return report

    n_wb = cfg.frame_length_out
    h_wb = cfg.frame_shift_out
    ratio = cfg.rate_ratio
    w_wb = get_window(cfg.window, n_wb)
    starts_wb = plan.starts.astype(np.int64) * ratio
    ref_frames = extract_frames(reference_samples, starts_wb, n_wb)

    sd_max = float(_ref_cfg(cfg, "sd_max_db", 7.0))
    ediff_max = float(_ref_cfg(cfg, "band_energy_diff_max_db", 5.0))
    missing_ratio_db = float(_ref_cfg(cfg, "wb_missing_high_ratio_db", -32.0))
    lsd_floor_db = float(_ref_cfg(cfg, "lsd_floor_db", -55.0))
    eval_lo_hz = int(_ref_cfg(cfg, "sd_eval_lo_hz", 20))
    eval_hi_hz = int(_ref_cfg(cfg, "sd_eval_hi_hz", cfg.high_band.hi_hz))
    k_eval_lo = max(1, eval_lo_hz // cfg.frequency_scale_hz)
    k_eval_hi = min(eval_hi_hz // cfg.frequency_scale_hz, n_wb // 2)
    high_lo, high_hi = high_bin_range(cfg)

    frame_count = len(result.frames)
    for i in range(frame_count):
        spec_ref = rfft_spectrum(ref_frames[i], w_wb)
        spec_rec = result.recon_spectra[i]

        sd_overall = _lsd_db_floored(spec_rec, spec_ref, k_eval_lo, k_eval_hi, lsd_floor_db)
        sd_low = _lsd_db_floored(spec_rec, spec_ref, max(1, cfg.k_low_lo), cfg.k_low_hi, lsd_floor_db)
        sd_high = _lsd_db_floored(spec_rec, spec_ref, high_lo, high_hi, lsd_floor_db)

        e_low_ref = band_mean_square(spec_ref, n_wb, 0, cfg.k_low_hi)
        e_high_ref = band_mean_square(spec_ref, n_wb, high_lo, high_hi)
        e_low_rec = float(result.energy_low_recon[i])
        e_high_rec = float(result.energy_high_recon[i])

        d_low_db = 10.0 * np.log10((e_low_rec + 1e-12) / (e_low_ref + 1e-12))
        d_high_db = 10.0 * np.log10((e_high_rec + 1e-12) / (e_high_ref + 1e-12))
        ref_high_low_ratio_db = 10.0 * np.log10((e_high_ref + 1e-12) / (e_low_ref + 1e-12))

        metrics_exceeded: list[str] = []
        if sd_overall > sd_max:
            metrics_exceeded.append(f"sd_overall={sd_overall:.2f}dB>{sd_max:g}dB")
        if abs(d_low_db) > ediff_max:
            metrics_exceeded.append(f"d_low={d_low_db:+.2f}dB|{d_low_db:.2f}|>{ediff_max:g}")
        if abs(d_high_db) > ediff_max:
            metrics_exceeded.append(f"d_high={d_high_db:+.2f}dB|{d_high_db:.2f}|>{ediff_max:g}")

        reference_missing = ref_high_low_ratio_db <= missing_ratio_db
        if reference_missing:
            report.reference_band_absent_indices.append(i)
        is_error = bool(metrics_exceeded)
        cause = ""
        criterion_source = ""
        if is_error:
            report.error_indices.append(i)
            if reference_missing:
                cause = REFERENCE_BAND_MISSING
                report.missing_frame_indices.append(i)
                criterion_source = (
                    "reference_energy_account: "
                    f"ref_high_low_ratio_db={ref_high_low_ratio_db:.2f} <= "
                    f"config.reference.wb_missing_high_ratio_db={missing_ratio_db:g}"
                    f"（e_high_ref={e_high_ref:.3e}, e_low_ref={e_low_ref:.3e}）；"
                    "超差指标集中在待重建高频带，判定为宽带参考本身高频缺失"
                )
            else:
                cause = RECON_STRATEGY_FAILURE
                report.failure_frame_indices.append(i)
                criterion_source = (
                    "recon_vs_reference_metrics: "
                    f"sd_overall={sd_overall:.2f}, sd_high={sd_high:.2f}, "
                    f"d_low_db={d_low_db:+.2f}, d_high_db={d_high_db:+.2f}；"
                    f"ref_high_low_ratio_db={ref_high_low_ratio_db:.2f} > {missing_ratio_db:g}，"
                    "参考高频能量正常，超差归因于重建策略"
                )

        report.rows.append(
            {
                "recording_id": result.recording_id,
                "frame_index": i,
                "sd_overall_db": sd_overall,
                "sd_low_db": sd_low,
                "sd_high_db": sd_high,
                "e_low_ref_ms": e_low_ref,
                "e_high_ref_ms": e_high_ref,
                "d_low_energy_db": d_low_db,
                "d_high_energy_db": d_high_db,
                "ref_high_low_ratio_db": ref_high_low_ratio_db,
                "reference_band_absent": reference_missing,
                "sd_max_db": sd_max,
                "band_energy_diff_max_db": ediff_max,
                "wb_missing_high_ratio_db": missing_ratio_db,
                "is_error_frame": is_error,
                "error_cause": cause,
                "exceeded_metrics": ";".join(metrics_exceeded),
                "classification_criterion_source": criterion_source,
            }
        )

    sd_all = np.array([row["sd_overall_db"] for row in report.rows])
    sd_high_all = np.array([row["sd_high_db"] for row in report.rows])
    d_high_all = np.array([row["d_high_energy_db"] for row in report.rows])
    d_low_all = np.array([row["d_low_energy_db"] for row in report.rows])
    report.summary = {
        "has_reference": True,
        "reference_path": str(plan.reference_path),
        "frame_count": frame_count,
        "thresholds": {
            "sd_max_db": sd_max,
            "band_energy_diff_max_db": ediff_max,
            "wb_missing_high_ratio_db": missing_ratio_db,
        "lsd_floor_db": lsd_floor_db,
            "sd_eval_bins_hz": [eval_lo_hz, eval_hi_hz],
        },
        "mean_sd_overall_db": float(sd_all.mean()),
        "median_sd_overall_db": float(np.median(sd_all)),
        "p95_sd_overall_db": float(np.percentile(sd_all, 95)),
        "mean_sd_high_db": float(sd_high_all.mean()),
        "mean_d_low_energy_db": float(d_low_all.mean()),
        "mean_abs_d_low_energy_db": float(np.abs(d_low_all).mean()),
        "mean_d_high_energy_db": float(d_high_all.mean()),
        "mean_abs_d_high_energy_db": float(np.abs(d_high_all).mean()),
        "error_frame_count": len(report.error_indices),
        "reference_band_absent_count": len(report.reference_band_absent_indices),
        "reference_band_absent_frames": report.reference_band_absent_indices,
        "reference_band_missing_count": len(report.missing_frame_indices),
        "recon_strategy_failure_count": len(report.failure_frame_indices),
        "reference_band_missing_frames": report.missing_frame_indices,
        "recon_strategy_failure_frames": report.failure_frame_indices,
        "error_frames": report.error_indices,
    }
    return report


def inter_batch_sd(spec_a: np.ndarray, spec_b: np.ndarray, cfg: FrameConfig) -> float:
    """两个批次重建谱之间的 LSD（同一 WB 网格）。"""
    high_lo, high_hi = high_bin_range(cfg)
    return _lsd_db(spec_a, spec_b, max(1, cfg.k_low_lo), high_hi)
