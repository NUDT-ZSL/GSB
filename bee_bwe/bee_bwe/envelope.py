"""低频谱包络/谐波峰估计与向高频带的确定性外推。

映射规则（每帧记录实际使用的比例）：

1. **频率刻度**：谐波峰判定严格在声明的整型刻度 ``frequency_scale_hz``
   （本项目默认 10 Hz，等于 ``8000 / frame_length``）对应的 FFT bin 上，
   记录的峰频率均为整数 Hz。
2. **谐波序列延续**：在整数候选 f0 网格上按谐波匹配打分估计 f0，
   取低频带内参与匹配的谐波峰，对 ``log A(f)`` 做加权线性拟合得到
   幅度滚降斜率，再外推高频带内同 f0 的更高次谐波线。
3. **包络形状频率缩放**：把平滑后的低频包络按
   ``mapping_ratio = high_center / low_center`` 缩放采样，作为高频
   非谐波（噪声/筑巢质感）包络底；谐波线与形状包络逐 bin 取大。
4. **相位延续**：对强谐波峰的相位（按 bin 排序后 unwrap）做加权
   线性拟合 ``phi(k)=a+b*k``，外推到高频 bin，供 ISTFT 确定性合成。

整个模块无随机数、无外部依赖，相同输入与参数下结果逐字段一致。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import FrameConfig
from .framing import get_window
from .spectrum import moving_average_edge

EPS = 1e-12


@dataclass
class Peak:
    bin_index: int
    freq_hz: int
    amplitude: float
    db: float
    prominence_db: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "bin_index": self.bin_index,
            "freq_hz": self.freq_hz,
            "amplitude": self.amplitude,
            "db": self.db,
            "prominence_db": self.prominence_db,
        }


@dataclass
class HarmonicLine:
    order: int
    freq_hz: int
    bin_index: int
    amplitude_raw: float
    amplitude_used: float
    clamped_ceiling: bool
    clamped_floor: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "harmonic_order": self.order,
            "freq_hz": self.freq_hz,
            "bin_index": self.bin_index,
            "amplitude_raw": self.amplitude_raw,
            "amplitude_used": self.amplitude_used,
            "clamped_ceiling": self.clamped_ceiling,
            "clamped_floor": self.clamped_floor,
        }


@dataclass
class FrameModel:
    frame_index: int
    tick_hz: int
    f0_hz: int | None
    f0_score: float
    peaks: list[Peak]
    harmonic_peaks: list[dict[str, Any]]
    high_lines: list[HarmonicLine]
    rolloff_intercept: float
    rolloff_slope_per_hz: float
    slope_db_per_khz: float
    rolloff_exponent: float
    fit_r2: float
    mapping_ratio: float
    low_center_hz: float
    high_center_hz: float
    phase_intercept: float
    phase_slope_per_bin: float
    env_low_curve: np.ndarray
    env_high_curve: np.ndarray
    noise_floor_magnitude: float
    max_low_peak_amplitude: float
    envelope_clamp_count: int
    envelope_out_of_bounds: bool
    harmonic_match_count: int
    expected_low_order_count: int
    harmonic_coverage: float
    high_spectrum: np.ndarray | None = None
    env_shape_curve: np.ndarray | None = None
    notes: list[str] = field(default_factory=list)

    def mapping_record(self) -> dict[str, Any]:
        return {
            "frame_index": self.frame_index,
            "frequency_scale_hz": self.tick_hz,
            "f0_hz": self.f0_hz if self.f0_hz is not None else "",
            "f0_score": self.f0_score,
            "mapping_rule": "harmonic_series_continuation+envelope_frequency_scale",
            "mapping_ratio": self.mapping_ratio,
            "low_center_hz": self.low_center_hz,
            "high_center_hz": self.high_center_hz,
            "rolloff_intercept_log_amp": self.rolloff_intercept,
            "rolloff_exponent": self.rolloff_exponent,
            "rolloff_slope_db_per_khz": self.slope_db_per_khz,
            "rolloff_fit_r2": self.fit_r2,
            "phase_intercept": self.phase_intercept,
            "phase_slope_per_bin": self.phase_slope_per_bin,
            "low_harmonic_matched": self.harmonic_match_count,
            "low_expected_orders": self.expected_low_order_count,
            "harmonic_coverage": self.harmonic_coverage,
            "high_line_count": len(self.high_lines),
            "envelope_clamp_count": self.envelope_clamp_count,
            "envelope_out_of_bounds": self.envelope_out_of_bounds,
            "notes": ";".join(self.notes),
        }


def _hcfg(cfg: FrameConfig) -> dict[str, Any]:
    return cfg.harmonic


def detect_peaks(magnitude: np.ndarray, tick_hz: int, hcfg: dict[str, Any]) -> list[Peak]:
    """在声明的整型刻度 bin 上做确定性局部极大 + 显著性筛选。"""
    k_count = magnitude.shape[0]
    db = 20.0 * np.log10(magnitude + EPS)
    interior = db[2 : max(3, k_count - 2)]
    floor_db = float(np.percentile(interior, 25)) if interior.size else float(db.min())
    prom_window_hz = float(hcfg.get("peak_prom_window_hz", 240.0))
    window_bins = max(3, int(round(prom_window_hz / max(1, tick_hz))))
    prom_min = float(hcfg.get("peak_prominence_db", 6.0))
    floor_margin = float(hcfg.get("peak_floor_margin_db", 8.0))
    max_peaks = int(hcfg.get("max_peaks", 32))

    candidates: list[Peak] = []
    for k in range(1, k_count - 1):
        if not (db[k] >= db[k - 1] and db[k] > db[k + 1]):
            continue
        left = db[max(0, k - window_bins) : k]
        right = db[k + 1 : min(k_count, k + window_bins + 1)]
        left_min = float(left.min()) if left.size else float(db[k])
        right_min = float(right.min()) if right.size else float(db[k])
        prominence = float(db[k] - max(left_min, right_min))
        if prominence < prom_min:
            continue
        if db[k] < floor_db + floor_margin:
            continue
        candidates.append(
            Peak(
                bin_index=int(k),
                freq_hz=int(k * tick_hz),
                amplitude=float(magnitude[k]),
                db=float(db[k]),
                prominence_db=prominence,
            )
        )
    # 确定性截断：显著性/幅度优先，同分时低频 bin 优先；最终按频率排序输出。
    candidates.sort(key=lambda p: (-p.prominence_db, -p.amplitude, p.bin_index))
    candidates = candidates[:max_peaks]
    candidates.sort(key=lambda p: p.bin_index)
    return candidates


def estimate_f0(
    peaks: list[Peak],
    tick_hz: int,
    hcfg: dict[str, Any],
    low_hi_hz: int = 3400,
) -> tuple[int | None, float]:
    """在 ``[min_f0, max_f0]`` 的整型刻度候选上按谐波匹配打分。"""
    if len(peaks) < 2:
        return None, 0.0
    f_min = int(hcfg.get("min_f0_hz", 80))
    f_max = int(hcfg.get("max_f0_hz", 400))
    tol_ticks = float(hcfg.get("harmonic_tolerance_ticks", 1.5))
    tol_hz = tick_hz * tol_ticks

    best_f0: int | None = None
    best_score = -1.0
    for f0 in range(f_min, f_max + 1, tick_hz):
        score = 0.0
        matched_orders: set[int] = set()
        for peak in peaks:
            order = int(round(peak.freq_hz / f0))
            if order <= 0:
                continue
            expected = order * f0
            dist = abs(peak.freq_hz - expected)
            if dist <= tol_hz:
                proximity = 1.0 - dist / tol_hz
                score += peak.amplitude * proximity
                matched_orders.add(order)
        # 晶格覆盖度：防止强谐波栈被误判为半频（如 260Hz 脉冲被当成 130Hz，
        # 因为所有峰都落在 130 的偶次谐波上）。完整 f0 晶格的期望阶数全部
        # 有峰支持时覆盖度为 1；半频候选只覆盖约一半阶数。
        n_expected = max(1, int(low_hi_hz // f0))
        coverage = len(matched_orders) / n_expected
        score = score * (0.35 + 0.65 * coverage) + 1e-6 * len(matched_orders)
        if score > best_score + 1e-15:
            best_score = score
            best_f0 = f0
    return best_f0, float(best_score)


def assign_low_harmonics(
    peaks: list[Peak],
    f0: int,
    low_hi_hz: int,
    tick_hz: int,
    tol_ticks: float,
) -> list[dict[str, Any]]:
    tol_hz = tick_hz * tol_ticks
    records: list[dict[str, Any]] = []
    max_order = int(low_hi_hz // f0)
    for order in range(1, max_order + 1):
        expected_freq = order * f0
        near = [p for p in peaks if abs(p.freq_hz - expected_freq) <= tol_hz]
        if not near:
            continue
        peak = max(near, key=lambda p: (p.amplitude, -p.bin_index))
        records.append(
            {
                "harmonic_order": order,
                "freq_hz": int(expected_freq),
                "peak_bin": peak.bin_index,
                "peak_freq_hz": peak.freq_hz,
                "amplitude": peak.amplitude,
                "db": peak.db,
                "prominence_db": peak.prominence_db,
            }
        )
    return records


def fit_rolloff(
    harmonic_peaks: list[dict[str, Any]],
    hcfg: dict[str, Any],
    reference_freq_hz: float = 1700.0,
) -> tuple[float, float, float, float, float]:
    """加权幂律滚降拟合 ``ln A = c + p ln f``。

    返回 ``(intercept, exponent, local_slope_db_per_khz_at_ref, r2, slope_per_hz)``。
    蜂类谐波幅度剖面近似 ``A_n ∝ n^-α``，即频率上的幂律；对数-对数拟合
    外推高次谐波比线性频率拟合更稳，且外推幅度是物理信号振幅口径。
    """
    default_exponent = float(hcfg.get("default_rolloff_exponent", -1.3))
    points = [p for p in harmonic_peaks if p.get("amplitude_physical", p.get("amplitude", 0.0)) > 0.0]
    if len(points) >= 2:
        freq = np.array([p["freq_hz"] for p in points], dtype=np.float64)
        amp = np.array(
            [p.get("amplitude_physical", p["amplitude"]) for p in points], dtype=np.float64
        )
        log_f = np.log(np.maximum(freq, 1.0))
        log_a = np.log(np.maximum(amp, EPS))
        weights = amp / amp.sum()
        sqrt_w = np.sqrt(weights)
        design = np.stack([np.ones_like(log_f), log_f], axis=1) * sqrt_w[:, None]
        target = log_a * sqrt_w
        coef, _res, _rank, _sv = np.linalg.lstsq(design, target, rcond=None)
        intercept, exponent = float(coef[0]), float(coef[1])
        fitted = intercept + exponent * log_f
        ss_res = float(np.sum((log_a - fitted) ** 2))
        ss_tot = float(np.sum((log_a - log_a.mean()) ** 2))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-30 else 1.0
    elif len(points) == 1:
        amp0 = float(points[0].get("amplitude_physical", points[0]["amplitude"]))
        intercept = float(np.log(max(amp0, EPS)) - default_exponent * np.log(max(points[0]["freq_hz"], 1.0)))
        exponent = default_exponent
        r2 = 0.0
    else:
        intercept = float(np.log(1e-3))
        exponent = default_exponent
        r2 = 0.0
    # 幂律在参考频率处的局部 dB/kHz 斜率：d(20log10 A)/df = (20/ln10) * p / f
    slope_db_khz = exponent * (20.0 / np.log(10.0)) / max(reference_freq_hz, 1.0) * 1000.0
    slope_per_hz = exponent / max(reference_freq_hz, 1.0)
    return intercept, exponent, float(slope_db_khz), float(np.clip(r2, -1.0, 1.0)), slope_per_hz


def synthesize_high_spectrum(
    model: "FrameModel",
    cfg: FrameConfig,
    synthesis_window_wb: np.ndarray,
) -> np.ndarray:
    """用与低带 STFT 相同的双窗约定构造高频复谱。

    对每条外推谐波，直接合成 ``w_wb · A_phys · cos(2π k j/N_wb + φ)``
    并做 rfft，使高频谱的窗展宽、系数归一化与低带复制路径完全一致，
    后续 ISTFT + 合成窗 OLA 才能无标定损失地重建。
    """
    n_wb = cfg.frame_length_out
    k_count = n_wb // 2 + 1
    high_spectrum = np.zeros(k_count, dtype=np.complex128)
    j = np.arange(n_wb, dtype=np.float64)
    for line in model.high_lines:
        k_bin = int(line.bin_index)
        phase = model.phase_intercept + model.phase_slope_per_bin * k_bin
        tone = line.amplitude_used * np.cos(2.0 * np.pi * k_bin * j / n_wb + phase)
        high_spectrum += np.fft.rfft(synthesis_window_wb * tone)
    return high_spectrum


def fit_phase_model(spectrum: np.ndarray, peaks: list[Peak]) -> tuple[float, float]:
    """强谐波峰相位的加权线性延续模型 ``phi(k)=a+b*k``。"""
    if len(peaks) >= 2:
        bins = np.array([p.bin_index for p in peaks], dtype=np.float64)
        phases = np.unwrap(np.array([np.angle(spectrum[p.bin_index]) for p in peaks], dtype=np.float64))
        amp = np.array([p.amplitude for p in peaks], dtype=np.float64)
        weights = amp / amp.sum() if amp.sum() > 0 else np.ones_like(amp) / len(amp)
        sqrt_w = np.sqrt(weights)
        design = np.stack([np.ones_like(bins), bins], axis=1) * sqrt_w[:, None]
        target = phases * sqrt_w
        coef, *_ = np.linalg.lstsq(design, target, rcond=None)
        return float(coef[0]), float(coef[1])
    return 0.0, 0.0


def build_frame_model(frame_index: int, spectrum_nb: np.ndarray, cfg: FrameConfig) -> FrameModel:
    """对单帧窄带谱执行完整的包络/谐波/外推/相位建模。"""
    hcfg = _hcfg(cfg)
    tick = int(cfg.frequency_scale_hz)
    n_bins_nb = cfg.frame_length // 2 + 1
    n_bins_wb = cfg.frame_length_out // 2 + 1

    magnitude = np.abs(spectrum_nb)
    peaks = detect_peaks(magnitude, tick, hcfg)
    f0, f0_score = estimate_f0(peaks, tick, hcfg, low_hi_hz=cfg.low_band.hi_hz)
    tol_ticks = float(hcfg.get("harmonic_tolerance_ticks", 1.5))
    harmonic_peaks = (
        assign_low_harmonics(peaks, f0, cfg.low_band.hi_hz, tick, tol_ticks) if f0 is not None else []
    )
    analysis_window_nb = get_window(cfg.window, cfg.frame_length)
    window_sum_nb = float(analysis_window_nb.sum())
    coeff_to_physical = 2.0 / max(window_sum_nb, EPS)
    for record in harmonic_peaks:
        record["amplitude_physical"] = float(record["amplitude"]) * coeff_to_physical
    intercept, exponent, slope_db_khz, r2, slope_per_hz = fit_rolloff(
        harmonic_peaks, hcfg, reference_freq_hz=cfg.low_band.center_hz
    )
    phase_intercept, phase_slope = fit_phase_model(spectrum_nb, peaks)

    db_full = 20.0 * np.log10(magnitude + EPS)
    smooth_bins = int(hcfg.get("envelope_smooth_bins", 31))
    env_low_smooth_db = moving_average_edge(db_full, smooth_bins)
    env_low_curve = 10.0 ** (env_low_smooth_db / 20.0)

    low_center = cfg.low_band.center_hz
    high_center = cfg.high_band.center_hz
    mapping_ratio = float(high_center / low_center) if low_center > 0 else 1.0

    # 频带形状缩放映射曲线（证据用，WB 系数尺度）：
    # high(f) 的形状取自 low(f / mapping_ratio) 的平滑包络。
    env_shape_nb_scale = np.zeros(n_bins_wb, dtype=np.float64)
    src_bins = np.arange(n_bins_nb, dtype=np.float64)
    for k in range(n_bins_wb):
        source_bin = (k * tick) / mapping_ratio / tick
        env_shape_nb_scale[k] = float(np.interp(source_bin, src_bins, env_low_curve))
    env_shape_curve = cfg.rate_ratio * env_shape_nb_scale

    noise_floor_coeff = float(np.percentile(magnitude[2:], 25)) if magnitude.size > 4 else float(magnitude.min())
    noise_floor = noise_floor_coeff
    max_low_peak_coeff = float(max((p.amplitude for p in peaks), default=float(magnitude.max())))
    max_low_peak_phys = max(
        (p.amplitude * coeff_to_physical for p in peaks),
        default=max_low_peak_coeff * coeff_to_physical,
    )
    ceiling_factor = float(hcfg.get("extrap_amp_ceiling_factor", 4.0))
    amplitude_ceiling = max_low_peak_phys * ceiling_factor
    amplitude_floor = noise_floor_coeff * coeff_to_physical * 0.5

    high_lines: list[HarmonicLine] = []
    clamp_count = 0
    oob = False
    notes: list[str] = []

    if f0 is not None:
        n_start = int(np.floor(cfg.high_band.lo_hz / f0)) + 1
        n_end = int(np.floor(cfg.high_band.hi_hz / f0))
        for order in range(n_start, n_end + 1):
            freq = order * f0
            k_bin = int(round(freq / tick))
            amp_raw = float(np.exp(intercept + exponent * np.log(max(freq, 1.0))))
            clamped_ceiling = amp_raw > amplitude_ceiling
            clamped_floor = amp_raw < amplitude_floor
            amp_used = float(min(max(amp_raw, amplitude_floor), amplitude_ceiling))
            if clamped_ceiling or clamped_floor:
                clamp_count += 1
            if clamped_ceiling:
                oob = True
                notes.append(f"harmonic_order_{order}_amplitude_clamped_to_ceiling")
            high_lines.append(
                HarmonicLine(
                    order=order,
                    freq_hz=int(freq),
                    bin_index=k_bin,
                    amplitude_raw=amp_raw,
                    amplitude_used=amp_used,
                    clamped_ceiling=bool(clamped_ceiling),
                    clamped_floor=bool(clamped_floor),
                )
            )

    exponent_range = cfg.confidence.get("rolloff_exponent_range", [-4.0, 0.5])
    if isinstance(exponent_range, (list, tuple)) and len(exponent_range) == 2:
        if exponent < float(exponent_range[0]) or exponent > float(exponent_range[1]):
            oob = True
            notes.append(f"rolloff_exponent_{exponent:.2f}_out_of_plausible_range_{exponent_range}")

    expected_orders = int(cfg.low_band.hi_hz // f0) if f0 is not None else 0
    matched = len(harmonic_peaks)
    coverage = float(matched / expected_orders) if expected_orders > 0 else 0.0
    min_matched = int(hcfg.get("min_matched_harmonics", 3))
    if f0 is None or matched < min_matched:
        notes.append("harmonic_structure_insufficient")
    if oob and not any("out_of_plausible" in n for n in notes):
        notes.append("envelope_extrapolation_out_of_bounds")

    model = FrameModel(
        frame_index=int(frame_index),
        tick_hz=tick,
        f0_hz=f0,
        f0_score=f0_score,
        peaks=peaks,
        harmonic_peaks=harmonic_peaks,
        high_lines=high_lines,
        rolloff_intercept=intercept,
        rolloff_slope_per_hz=slope_per_hz,
        slope_db_per_khz=slope_db_khz,
        rolloff_exponent=float(exponent),
        fit_r2=r2,
        mapping_ratio=mapping_ratio,
        low_center_hz=float(low_center),
        high_center_hz=float(high_center),
        phase_intercept=phase_intercept,
        phase_slope_per_bin=phase_slope,
        env_low_curve=env_low_curve,
        env_high_curve=np.zeros(n_bins_wb, dtype=np.float64),
        env_shape_curve=env_shape_curve,
        noise_floor_magnitude=noise_floor,
        max_low_peak_amplitude=max_low_peak_coeff,
        envelope_clamp_count=clamp_count,
        envelope_out_of_bounds=oob,
        harmonic_match_count=matched,
        expected_low_order_count=expected_orders,
        harmonic_coverage=coverage,
        notes=notes,
    )
    synthesis_window_wb = get_window(cfg.window, cfg.frame_length_out)
    model.high_spectrum = synthesize_high_spectrum(model, cfg, synthesis_window_wb)
    model.env_high_curve = np.abs(model.high_spectrum)
    return model
