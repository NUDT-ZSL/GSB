"""汉宁窗、分帧、基2 FFT 幅值/相位谱与特征频带能量计算。

幅值谱采用单边幅值修正：
    A[0] = |X[0]| / W,  A[N/2] = |X[N/2]| / W,  A[k] = 2|X[k]| / W
其中 W = Σ w[n] 为窗函数相干增益和，``window_correction_coef = L / W``
即汉宁窗的幅值修正系数（约为 2）。

频带能量使用单边 Parseval 功率线 ``p[k]``：
    p[0]=|X[0]|², p[N/2]=|X[N/2]|², p[k]=2|X[k]|² (1<=k<N/2)
于是 Σ_k p[k] = Σ_all |X[k]|² = N_fft · Σ_n |w[n]x[n]|²，
频带能量比 ``E_b / Σ p`` 与补零倍数无关，且可精确回读重算。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .dft import is_pow2, next_pow2, radix2_fft


SILENT_MARKER = "SILENT"


def hann_window(length: int) -> np.ndarray:
    """对称汉宁窗 w[n] = 0.5 - 0.5 cos(2π n/(L-1))。"""
    length = int(length)
    if length <= 1:
        return np.ones(1, dtype=np.float64)
    index = np.arange(length, dtype=np.float64)
    return 0.5 - 0.5 * np.cos(2.0 * np.pi * index / (length - 1))


def frame_starts(total_samples: int, frame_length: int, hop_length: int) -> list[int]:
    """返回分帧起始样点索引。

    - 信号短于帧长时只取一帧（长度为实际信号长度）；
    - 否则按 hop 步进切帧，并保证最后一帧对齐信号末尾（尾帧可能重叠更多）。
    """
    total_samples = int(total_samples)
    frame_length = int(frame_length)
    hop_length = int(hop_length)
    if hop_length <= 0:
        raise ValueError("hop_length 必须为正")
    if total_samples <= frame_length:
        return [0]
    starts = list(range(0, total_samples - frame_length + 1, hop_length))
    tail_start = total_samples - frame_length
    if not starts or starts[-1] != tail_start:
        starts.append(tail_start)
    return sorted(set(starts))


@dataclass
class FrameSpectrum:
    start: int
    segment: np.ndarray
    window: np.ndarray
    freqs: np.ndarray
    amplitude: np.ndarray
    phase: np.ndarray
    power_line: np.ndarray
    complex_positive: np.ndarray
    window_sum: float
    window_length: int
    fft_length: int
    zero_pad_samples: int
    window_correction_coef: float
    coherent_gain: float
    frame_energy: float


def analyze_frame(segment: np.ndarray, fs_hz: float, pad_to_pow2: bool = True,
                  start: int = 0) -> FrameSpectrum:
    """对单帧施加汉宁窗并执行基2 FFT，返回幅值谱、相位谱与单边功率线。"""
    seg = np.asarray(segment, dtype=np.float64)
    window_length = seg.shape[0]
    window = hann_window(window_length)
    window_sum = float(window.sum())
    windowed = seg * window

    fft_length = next_pow2(window_length) if pad_to_pow2 else window_length
    zero_pad_samples = int(fft_length - window_length)
    if zero_pad_samples > 0:
        padded = np.zeros(fft_length, dtype=np.float64)
        padded[:window_length] = windowed
    else:
        padded = windowed

    spectrum = radix2_fft(padded)
    freqs = np.arange(fft_length, dtype=np.float64) * float(fs_hz) / fft_length
    half = fft_length // 2
    positive = spectrum[: half + 1]

    amplitude = np.zeros(half + 1, dtype=np.float64)
    amplitude[0] = np.abs(positive[0]) / window_sum
    amplitude[half] = np.abs(positive[half]) / window_sum
    if half > 1:
        amplitude[1:half] = 2.0 * np.abs(positive[1:half]) / window_sum

    phase = np.angle(positive)
    power_line = np.empty(half + 1, dtype=np.float64)
    power_line[0] = np.abs(positive[0]) ** 2
    power_line[half] = np.abs(positive[half]) ** 2
    if half > 1:
        power_line[1:half] = 2.0 * np.abs(positive[1:half]) ** 2

    return FrameSpectrum(
        start=int(start),
        segment=seg,
        window=window,
        freqs=freqs[: half + 1],
        amplitude=amplitude,
        phase=phase,
        power_line=power_line,
        complex_positive=positive,
        window_sum=window_sum,
        window_length=window_length,
        fft_length=int(fft_length),
        zero_pad_samples=zero_pad_samples,
        window_correction_coef=float(window_length / window_sum),
        coherent_gain=float(window_sum / window_length),
        frame_energy=float(np.mean(seg ** 2)),
    )


def band_masks(freqs: np.ndarray, bands: list[dict[str, Any]]) -> list[np.ndarray]:
    """按频带上下界生成频点掩码。频带首尾相接，末带包含 Nyquist 点。"""
    masks: list[np.ndarray] = []
    last_index = len(bands) - 1
    for index, band in enumerate(bands):
        low = float(band["lo_hz"])
        high = float(band["hi_hz"])
        if index == last_index:
            mask = (freqs >= low) & (freqs <= high)
        else:
            mask = (freqs >= low) & (freqs < high)
        masks.append(mask)
    return masks


def band_energies_from_power(power_line: np.ndarray, freqs: np.ndarray,
                             bands: list[dict[str, Any]]) -> tuple[np.ndarray, float, list[np.ndarray]]:
    """从单边功率线统计各特征频带能量与总能量。"""
    masks = band_masks(freqs, bands)
    energies = np.array([float(power_line[mask].sum()) for mask in masks], dtype=np.float64)
    total = float(power_line.sum())
    return energies, total, masks


def peak_search(amplitude: np.ndarray, freqs: np.ndarray, top_k: int = 5) -> dict[str, Any]:
    """峰值搜索：返回最大幅值频点与前 top_k 个峰（按幅值排序的频点）。"""
    k0 = int(np.argmax(amplitude))
    order = np.argsort(amplitude)[::-1][:top_k]
    top_peaks = [
        {"bin": int(k), "freq_hz": float(freqs[k]), "amplitude": float(amplitude[k])}
        for k in order
    ]
    return {
        "peak_bin": k0,
        "coarse_freq_hz": float(freqs[k0]),
        "peak_amplitude": float(amplitude[k0]),
        "top_peaks": top_peaks,
    }


def detect_quiet_regions(signal: np.ndarray, fs_hz: float, gate: float,
                         window_samples: int = 256, hop_samples: int = 128,
                         relative_ratio: float = 0.05) -> dict[str, Any]:
    """用短窗能量包络检测波形内部的静默/极低能量区间。

    判定阈值取绝对静默门限与“中位短窗能量 × relative_ratio”的较大者，
    既能识别接近数字静默的区间，也能识别被生成器压低的局部低能量段。
    """
    total = int(signal.shape[0])
    if total < window_samples:
        window_samples = max(1, total)
        hop_samples = window_samples
    energies = []
    centers = []
    for start in range(0, total - window_samples + 1, hop_samples):
        frame = signal[start:start + window_samples]
        energies.append(float(np.mean(frame ** 2)))
        centers.append(start + window_samples / 2.0)
    if not energies:
        return {"count": 0, "total_duration_s": 0.0, "runs": []}
    energy_array = np.asarray(energies, dtype=np.float64)
    threshold = max(float(gate), float(np.median(energy_array)) * relative_ratio)
    low = energy_array < threshold
    runs = []
    index = 0
    while index < len(low):
        if not low[index]:
            index += 1
            continue
        start_index = index
        while index + 1 < len(low) and low[index + 1]:
            index += 1
        start_sample = int(centers[start_index] - window_samples / 2.0)
        end_sample = int(centers[index] + window_samples / 2.0)
        start_sample = max(0, start_sample)
        end_sample = min(total, end_sample)
        run_energy = float(energy_array[start_index:index + 1].min())
        runs.append({
            "start_s": start_sample / float(fs_hz),
            "end_s": end_sample / float(fs_hz),
            "duration_s": (end_sample - start_sample) / float(fs_hz),
            "min_window_energy": run_energy,
        })
        index += 1
    return {
        "threshold_energy": threshold,
        "window_samples": window_samples,
        "hop_samples": hop_samples,
        "count": len(runs),
        "total_duration_s": float(sum(run["duration_s"] for run in runs)),
        "runs": runs,
    }


def analyze_recording(signal: np.ndarray, fs_hz: float, cfg: dict[str, Any],
                      bands: list[dict[str, Any]]) -> dict[str, Any]:
    """对一段（一个通道）波形完成分帧谱分析与频带统计。

    返回可 JSON 序列化的统计字典，以及以下划线开头的内存数组字段：
    ``power_array``（帧平均单边功率线）、``freqs_array``、``amplitude_array``、
    ``phase_array``、``frames``（含每帧 FrameSpectrum）。
    """
    framing_cfg = cfg["framing"]
    frame_length = int(framing_cfg["frame_length"])
    hop_length = int(framing_cfg["hop_length"])
    pad_to_pow2 = bool(cfg.get("fft", {}).get("pad_to_next_pow2", True))

    cleaned = np.asarray(signal, dtype=np.float64)
    if cleaned.ndim != 1:
        raise ValueError("波形必须是一维单通道数组")
    cleaned = cleaned - float(np.mean(cleaned))
    total_samples = int(cleaned.shape[0])

    starts = frame_starts(total_samples, frame_length, hop_length)
    frames: list[FrameSpectrum] = []
    amplitude_sum = None
    power_sum = None
    for start in starts:
        end = min(start + frame_length, total_samples)
        segment = cleaned[start:end]
        frame_spec = analyze_frame(segment, fs_hz, pad_to_pow2=pad_to_pow2, start=start)
        frames.append(frame_spec)
        amplitude_sum = frame_spec.amplitude if amplitude_sum is None else amplitude_sum + frame_spec.amplitude
        power_sum = frame_spec.power_line if power_sum is None else power_sum + frame_spec.power_line

    frame_count = len(frames)
    amplitude_avg = amplitude_sum / frame_count
    power_avg = power_sum / frame_count
    freqs = frames[0].freqs

    energies, total_spectrum_energy, masks = band_energies_from_power(power_avg, freqs, bands)
    raw_energy = float(np.mean(cleaned ** 2))
    gate = float(cfg["silence"]["energy_gate"])
    silent = raw_energy < gate

    if silent:
        ratios: list[float | None] = [None for _ in bands]
        ratio_values = [0.0 for _ in bands]
    else:
        ratio_values = [float(e / total_spectrum_energy) if total_spectrum_energy > 0 else 0.0
                        for e in energies]
        ratios = [float(value) for value in ratio_values]

    peak = peak_search(amplitude_avg, freqs)
    representative_index = int(np.argmax([frame.frame_energy for frame in frames]))
    representative = frames[representative_index]
    quiet_frame_count = int(sum(1 for frame in frames if frame.frame_energy < gate))
    quiet_regions = detect_quiet_regions(cleaned, fs_hz, gate)

    frame_records = []
    for frame in frames:
        frame_peak_k = int(np.argmax(frame.amplitude))
        frame_records.append({
            "start_sample": frame.start,
            "end_sample": frame.start + frame.window_length,
            "window_length": frame.window_length,
            "hop_step": hop_length,
            "overlap_samples": max(0, frame.window_length - hop_length),
            "fft_length": frame.fft_length,
            "zero_pad_samples": frame.zero_pad_samples,
            "window_correction_coef": frame.window_correction_coef,
            "frame_energy": frame.frame_energy,
            "peak_bin": int(frame_peak_k),
            "peak_freq_hz": float(frame.freqs[frame_peak_k]),
        })

    return {
        "n_samples": total_samples,
        "fs_hz": float(fs_hz),
        "raw_energy": raw_energy,
        "silent": silent,
        "silence_gate": gate,
        "marker": cfg["silence"]["marker"] if silent else None,
        "framing": {
            "configured_frame_length": frame_length,
            "hop_length": hop_length,
            "overlap_step_samples": max(0, frame_length - hop_length),
            "frame_count": frame_count,
            "quiet_frame_count": quiet_frame_count,
            "frames": frame_records,
            "pad_to_next_pow2": pad_to_pow2,
            "per_frame_zero_pad": [frame.zero_pad_samples for frame in frames],
            "base_fft_length": frames[0].fft_length,
            "window_correction_coef": frames[0].window_correction_coef,
            "window_coherent_gain": frames[0].coherent_gain,
            "actual_valid_samples": total_samples,
            "length_is_pow2": is_pow2(total_samples),
        },
        "bands": {
            "band_ids": [band["band_id"] for band in bands],
            "energies": [float(e) for e in energies],
            "total_energy": float(total_spectrum_energy),
            "ratios": ratios,
            "ratio_values_numeric": ratio_values,
        },
        "coarse_peak": peak,
        "representative_frame_index": representative_index,
        "quiet_regions": quiet_regions,
        "_power_array": power_avg,
        "_amplitude_array": amplitude_avg,
        "_phase_array": representative.phase,
        "_freqs_array": freqs,
        "_frames": frames,
    }
