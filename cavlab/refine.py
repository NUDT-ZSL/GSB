"""粗主频细化：频域补零插值 + 相位差校正 + 频带边界能量。

相位差校正利用相邻分帧（帧起点间隔已知）中同一粗谱线的相位推进：
    Δθ = wrap(θ_companion - θ_reference)
    f_phase = (Δθ + 2π m) / (2π Δt)
其中整周模糊数 m 由粗主频就近确定。汉宁窗在各帧坐标中形状相同，
其窗相位项在相位差中抵消。补零仅提高频域采样密度，不增加信息量；
相位差校正给出亚 bin 频率。全部计算确定性、无随机量。
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .dft import radix2_fft


def _one_sided_power(spectrum_full: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n_fft = spectrum_full.shape[0]
    half = n_fft // 2
    positive = spectrum_full[: half + 1]
    power = np.empty(half + 1, dtype=np.float64)
    power[0] = np.abs(positive[0]) ** 2
    power[half] = np.abs(positive[half]) ** 2
    if half > 1:
        power[1:half] = 2.0 * np.abs(positive[1:half]) ** 2
    freqs = np.arange(half + 1, dtype=np.float64)
    return freqs, power


def _fft_at_length(segment: np.ndarray, window: np.ndarray, n_fft: int) -> np.ndarray:
    windowed = segment * window
    buffer = np.zeros(n_fft, dtype=np.float64)
    buffer[: windowed.shape[0]] = windowed
    return radix2_fft(buffer)


def _edge_records(fine_freqs: np.ndarray, fine_power: np.ndarray,
                  bands: list[dict[str, Any]], guard_hz: float,
                  f_refined: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    edges: list[tuple[str, float]] = []
    for band in bands:
        edges.append((f"{band['band_id']}_lo", float(band["lo_hz"])))
        edges.append((f"{band['band_id']}_hi", float(band["hi_hz"])))
    unique_edges: dict[float, str] = {}
    for edge_id, value in edges:
        if value not in unique_edges:
            unique_edges[value] = edge_id.replace("_lo", "").replace("_hi", "")

    records = []
    nearest = None
    for edge_hz in sorted(unique_edges):
        edge_tag = unique_edges[edge_hz]
        mask = np.abs(fine_freqs - edge_hz) <= guard_hz
        energy_guard = float(fine_power[mask].sum())
        side_low = float(fine_power[mask & (fine_freqs < edge_hz)].sum())
        side_high = float(fine_power[mask & (fine_freqs > edge_hz)].sum())
        distance = float(f_refined - edge_hz)
        record = {
            "edge_id": f"EDGE_{edge_tag}_{edge_hz:g}HZ",
            "edge_hz": edge_hz,
            "guard_hz": guard_hz,
            "energy_near_edge": energy_guard,
            "energy_side_low": side_low,
            "energy_side_high": side_high,
            "main_distance_hz": distance,
        }
        records.append(record)
        if nearest is None or abs(distance) < abs(nearest["main_distance_hz"]):
            nearest = record

    crossing = None
    if nearest is not None:
        denom = nearest["energy_near_edge"] + 1e-300
        crossing = {
            "nearest_edge_id": nearest["edge_id"],
            "nearest_edge_hz": nearest["edge_hz"],
            "main_to_edge_distance_hz": nearest["main_distance_hz"],
            "guard_hz": nearest["guard_hz"],
            "boundary_energy": nearest["energy_near_edge"],
            "energy_on_low_side": nearest["energy_side_low"],
            "energy_on_high_side": nearest["energy_side_high"],
            "cross_side_ratio": float(min(nearest["energy_side_low"], nearest["energy_side_high"]) / denom),
            "within_guard": bool(abs(nearest["main_distance_hz"]) <= guard_hz),
        }
    return records, crossing or {}


def refine_main_frequency(segment_result: dict[str, Any], cfg: dict[str, Any],
                         bands: list[dict[str, Any]]) -> dict[str, Any]:
    """对单段分析结果执行补零 + 相位差细化，并计算边界能量。"""
    rcfg = cfg["refine"]
    fs_hz = float(segment_result["fs_hz"])
    frames = segment_result["_frames"]
    ref_index = int(segment_result["representative_frame_index"])
    reference = frames[ref_index]

    k_coarse = int(segment_result["coarse_peak"]["peak_bin"])
    f_coarse = float(segment_result["coarse_peak"]["coarse_freq_hz"])
    base_fft_length = int(reference.fft_length)
    base_bin_hz = fs_hz / base_fft_length

    pad_factor = int(rcfg["zero_pad_factor"])
    if pad_factor <= 0 or (pad_factor & (pad_factor - 1)) != 0:
        raise ValueError("refine.zero_pad_factor 必须是 2 的整数幂")
    refine_fft_length = base_fft_length * pad_factor
    if refine_fft_length & (refine_fft_length - 1):
        raise ValueError("补零后 FFT 长度必须为 2 的整数幂")

    # 1) 频域补零插值谱（基于代表帧的汉宁窗数据）
    fine_spectrum_full = _fft_at_length(reference.segment, reference.window, refine_fft_length)
    fine_freqs_full = np.arange(refine_fft_length, dtype=np.float64) * fs_hz / refine_fft_length
    fine_freqs, fine_power = _one_sided_power(fine_spectrum_full)
    fine_freqs_pos = fine_freqs_full[: refine_fft_length // 2 + 1]

    center_fine_bin = k_coarse * pad_factor
    search_half = int(rcfg["search_half_bins"]) * pad_factor
    low_k = max(1, center_fine_bin - search_half)
    high_k = min(refine_fft_length // 2, center_fine_bin + search_half)
    local_peak = int(np.argmax(np.abs(fine_spectrum_full[low_k: high_k + 1])))
    k_fine = low_k + local_peak
    f_zero_pad = float(fine_freqs_pos[k_fine])

    # 2) 相位差校正（参考帧与相邻帧）
    phase_info: dict[str, Any] = {
        "phase_diff_applied": False,
        "companion_frame_index": None,
        "shift_samples": 0,
        "time_shift_s": 0.0,
        "phase_difference_rad": None,
        "wrap_cycles_m": None,
        "f_phase_corrected_hz": None,
    }
    step = int(rcfg.get("phase_shift_frames", 1))
    companion = None
    companion_index = None
    if ref_index + step < len(frames):
        companion = frames[ref_index + step]
        companion_index = ref_index + step
    elif ref_index - step >= 0:
        companion = frames[ref_index - step]
        companion_index = ref_index - step

    f_refined = f_zero_pad
    if companion is not None:
        ref_fft = _fft_at_length(reference.segment, reference.window, base_fft_length)
        comp_fft = _fft_at_length(companion.segment, companion.window, base_fft_length)
        theta_ref = float(np.angle(ref_fft[k_coarse]))
        theta_comp = float(np.angle(comp_fft[k_coarse]))
        delta_theta = float(np.angle(np.exp(1j * (theta_comp - theta_ref))))
        shift_samples = int(companion.start - reference.start)
        dt_seconds = shift_samples / fs_hz
        if dt_seconds != 0.0:
            cycles_guess = f_coarse * dt_seconds
            wrap_m = int(round(cycles_guess - delta_theta / (2.0 * np.pi)))
            f_phase = (delta_theta / (2.0 * np.pi) + wrap_m) / dt_seconds
            phase_info.update({
                "phase_diff_applied": True,
                "companion_frame_index": companion_index,
                "shift_samples": shift_samples,
                "time_shift_s": float(dt_seconds),
                "phase_at_reference_rad": theta_ref,
                "phase_at_companion_rad": theta_comp,
                "phase_difference_rad": delta_theta,
                "wrap_cycles_m": wrap_m,
                "f_phase_corrected_hz": float(f_phase),
            })
            f_refined = float(f_phase)

    # 3) 频带边界能量（细谱 + 以基础 bin 宽度为尺度的保护窗）
    guard_hz = float(rcfg["boundary_guard_base_bins"]) * base_bin_hz
    edge_records, nearest_crossing = _edge_records(
        fine_freqs_pos, fine_power, bands, guard_hz, f_refined
    )

    delta_coarse = f_refined - f_coarse
    result = {
        "coarse_freq_hz": f_coarse,
        "coarse_peak_bin": k_coarse,
        "base_bin_hz": base_bin_hz,
        "f_zero_pad_hz": f_zero_pad,
        "f_refined_hz": float(f_refined),
        "delta_vs_coarse_hz": float(delta_coarse),
        "abs_correction_residual_hz": float(abs(delta_coarse)),
        "residual_vs_zeropad_hz": float(f_refined - f_zero_pad),
        "zero_pad_factor": pad_factor,
        "base_fft_length": base_fft_length,
        "refine_fft_length": refine_fft_length,
        "fine_bin_hz": fs_hz / refine_fft_length,
        "window_correction_coef": float(reference.window_correction_coef),
        "window_coherent_gain": float(reference.coherent_gain),
        "boundary_guard_hz": guard_hz,
        "boundary_crossing": nearest_crossing,
        "edge_energy_records": edge_records,
        **phase_info,
    }
    return result
