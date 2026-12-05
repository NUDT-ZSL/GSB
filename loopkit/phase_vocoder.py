"""基于 STFT 与相位累加器的保持音高时长伸缩（相位声码器）。

实现要点
--------
1. 周期 Hann 窗做短时傅里叶分析，分析跳步 ``hop``（默认 N/4，满足 COLA）。
2. 由相邻帧相位差估计每个频 bin 的瞬时频率（相位偏差卷绕到 [-pi, pi]）。
3. 输出帧按 ``p_o = o / alpha`` 重映射到输入帧位置，幅度线性插值；
   合成相位由瞬时频率乘以合成跳步（等于分析跳步）逐帧累加，因此音高保持。
4. 重叠相加（OLA）并用窗平方和归一化，输出长度显式裁剪/补零到目标采样数。

``alpha = 输出时长 / 输入时长``：alpha<1 加速缩短，alpha>1 放慢拉长。
"""
from __future__ import annotations

import numpy as np
from numpy.fft import irfft, rfft

PV_VERSION = "phase-vocoder-v2-padded"


def periodic_hann(n_fft: int) -> np.ndarray:
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(n_fft) / n_fft))


def phase_vocoder_stretch(
    x: np.ndarray,
    alpha: float,
    n_fft: int = 2048,
    hop: int = 512,
    target_len: int | None = None,
) -> np.ndarray:
    """对单声道信号做相位声码器时长伸缩。

    Parameters
    ----------
    x : 输入浮点信号。
    alpha : 输出/输入时长比。
    n_fft, hop : STFT 窗长与分析跳步。
    target_len : 显式指定输出采样数；缺省为 ``round(len(x)*alpha)``。
    """
    if alpha <= 0:
        raise ValueError("伸缩比例 alpha 必须为正数")
    x = np.asarray(x, dtype=np.float64)
    length = len(x)
    # 两端补 n_fft 零填充：保证裁剪区间内每个采样都有多个 OLA 帧覆盖，
    # 避免边缘单帧处“合成窗相乘 / 窗平方和归一”在窗零点附近放大。
    pad = n_fft
    x_padded = np.concatenate([np.zeros(pad, dtype=np.float64), x, np.zeros(pad, dtype=np.float64)])
    work = x_padded
    work_len = len(work)
    window = periodic_hann(n_fft)
    n_bins = n_fft // 2 + 1
    phi_advance = 2.0 * np.pi * np.arange(n_bins) * hop / n_fft

    # 帧起点：左对齐分帧，末尾不足一帧时补零，并保证最后一帧锚定到结尾。
    starts = list(range(0, max(1, work_len - n_fft + 1), hop))
    if not starts or starts[-1] + n_fft < work_len:
        starts.append(max(0, work_len - n_fft))
    n_frames = len(starts)

    spectrum = np.empty((n_frames, n_bins), dtype=np.complex128)
    for frame_idx, start in enumerate(starts):
        segment = np.zeros(n_fft, dtype=np.float64)
        valid = min(n_fft, work_len - start)
        if valid > 0:
            segment[:valid] = work[start : start + valid]
        spectrum[frame_idx] = rfft(segment * window)

    # 每帧的瞬时角频率（rad/样本）；ifreq[m] 由第 m-1 -> m 帧的相位推进得到。
    ifreq = np.empty((n_frames, n_bins), dtype=np.float64)
    ifreq[0] = phi_advance / hop
    for frame_idx in range(1, n_frames):
        delta = np.angle(spectrum[frame_idx]) - np.angle(spectrum[frame_idx - 1]) - phi_advance
        delta = (delta + np.pi) % (2.0 * np.pi) - np.pi
        ifreq[frame_idx] = (phi_advance + delta) / hop

    out_frames = int(np.floor((n_frames - 1) * alpha)) + 1
    out_len = out_frames * hop + n_fft
    out = np.zeros(out_len, dtype=np.float64)
    norm = np.zeros(out_len, dtype=np.float64)
    phase_acc = np.angle(spectrum[0]).copy()

    for out_idx in range(out_frames):
        position = out_idx / alpha
        m0 = int(np.floor(position))
        m0 = min(m0, n_frames - 1)
        m1 = min(m0 + 1, n_frames - 1)
        frac = position - m0

        magnitude = (1.0 - frac) * np.abs(spectrum[m0]) + frac * np.abs(spectrum[m1])
        if out_idx == 0:
            phase = np.angle(spectrum[0])
        else:
            inst_freq = (1.0 - frac) * ifreq[m0] + frac * ifreq[m1]
            phase_acc = phase_acc + inst_freq * hop
            phase = phase_acc

        frame = irfft(magnitude * np.exp(1j * phase), n_fft)
        pos = out_idx * hop
        out[pos : pos + n_fft] += frame * window
        norm[pos : pos + n_fft] += window * window

    y = out / np.maximum(norm, 1e-12)
    if target_len is None:
        target_len = int(round(length * alpha))
    # 裁剪出原始信号（填充区之后）经伸缩映射后的区间。
    crop_start = int(round(pad * alpha))
    crop_end = crop_start + target_len
    if crop_end <= len(y):
        y = y[crop_start:crop_end].copy()
    else:
        segment = y[crop_start:] if crop_start < len(y) else np.zeros(0, dtype=np.float64)
        y = np.pad(segment, (0, max(0, target_len - len(segment))))[:target_len].copy()
    return y


def estimate_f0(
    x: np.ndarray,
    sample_rate: int,
    f_guess: float | None = None,
    f_min: float = 40.0,
    f_max: float = 2000.0,
    zero_pad_nfft: int = 1 << 20,
) -> float:
    """高精度基频估计：加 Hann 窗 + 零填充 FFT + 峰值抛物线插值。"""
    x = np.asarray(x, dtype=np.float64)
    if len(x) < 16:
        return float("nan")
    window = np.hanning(len(x))
    spectrum = np.abs(np.fft.rfft(x * window, n=zero_pad_nfft))
    freqs = np.fft.rfftfreq(zero_pad_nfft, d=1.0 / sample_rate)
    if f_guess is not None:
        lo = max(f_min, f_guess * 0.8)
        hi = min(f_max, f_guess * 1.2)
    else:
        lo, hi = f_min, f_max
    band = np.where((freqs >= lo) & (freqs <= hi))[0]
    if len(band) == 0:
        return float("nan")
    local = int(np.argmax(spectrum[band]))
    idx = int(band[local])
    if idx <= 0 or idx >= len(spectrum) - 1:
        return float(freqs[idx])
    a, b, c = spectrum[idx - 1], spectrum[idx], spectrum[idx + 1]
    denominator = a - 2.0 * b + c
    shift = 0.5 * (a - c) / denominator if abs(denominator) > 1e-30 else 0.0
    shift = float(np.clip(shift, -1.0, 1.0))
    bin_width = sample_rate / zero_pad_nfft
    return float(freqs[idx] + shift * bin_width)
