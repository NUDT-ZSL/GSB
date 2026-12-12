"""音频 I/O 与轻量 DSP：重采样、FFT 滤波、log-mel 特征、起音/能量包络。

仅依赖 NumPy 与 soundfile；滤波与特征全部用 FFT/帧处理实现，
保证在题目给定的离线环境中可重复运行。
"""
from __future__ import annotations

import numpy as np
import soundfile as sf

SR = 16000
HOP = 160          # 10 ms 帧移
WIN = 400          # 25 ms 窗长
NFFT = 512
N_MELS = 24
FMIN = 120.0
FMAX = 7600.0


def load_wav(path) -> tuple[np.ndarray, int]:
    """读取单声道 WAV 为 float32，并统一到 16 kHz。"""
    data, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1).astype(np.float32)
    if sr != SR:
        data = resample_linear(data, sr, SR).astype(np.float32)
    return data, SR


def write_wav(path, audio: np.ndarray, sr: int = SR) -> None:
    """写 16-bit PCM 单声道 WAV。"""
    audio = np.clip(audio, -1.0, 1.0).astype(np.float32)
    sf.write(str(path), audio, sr, subtype="PCM_16")


def resample_linear(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out or len(x) == 0:
        return x
    n_out = int(round(len(x) * sr_out / sr_in))
    pos = np.arange(n_out, dtype=np.float64) * (sr_in / sr_out)
    i0 = np.floor(pos).astype(np.int64)
    i1 = np.minimum(i0 + 1, len(x) - 1)
    frac = (pos - i0).astype(np.float32)
    return x[i0] * (1.0 - frac) + x[i1] * frac


def fft_shape_filter(x: np.ndarray, sr: int, kind: str = "lowpass",
                     cutoff: float = 1000.0, order: int = 2) -> np.ndarray:
    """零相位 FFT 整形滤波（实值幅度响应），用于轰鸣/噪声塑形。"""
    if len(x) == 0:
        return x
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), d=1.0 / sr)
    if kind == "lowpass":
        gain = 1.0 / np.sqrt(1.0 + (freqs / max(cutoff, 1.0)) ** (2 * order))
    elif kind == "highpass":
        gain = 1.0 / np.sqrt(1.0 + (max(cutoff, 1.0) / np.maximum(freqs, 1e-9)) ** (2 * order))
    elif kind == "bandpass":
        hp = 1.0 / np.sqrt(1.0 + (max(cutoff[0], 1.0) / np.maximum(freqs, 1e-9)) ** (2 * order))
        lp = 1.0 / np.sqrt(1.0 + (freqs / max(cutoff[1], 1.0)) ** (2 * order))
        gain = hp * lp
    else:
        raise ValueError(kind)
    return np.fft.irfft(spec * gain, n=len(x)).astype(np.float32)


def highpass(x: np.ndarray, sr: int = SR, cutoff: float = 80.0,
             order: int = 2) -> np.ndarray:
    """低内存高通滤波：优先 scipy 二阶节 IIR（O(n)），缺失时回退 FFT 整形。"""
    try:
        from scipy.signal import butter, sosfilt
        sos = butter(order, cutoff / (sr / 2.0), btype="high", output="sos")
        y = sosfilt(sos, x.astype(np.float32, copy=False))
        return np.asarray(y, dtype=np.float32)
    except Exception:
        return fft_shape_filter(x, sr, kind="highpass", cutoff=cutoff, order=order)


def _hz_to_mel(f: float) -> float:
    return 2595.0 * np.log10(1.0 + f / 700.0)


def _mel_to_hz(m: float) -> float:
    return 700.0 * (10.0 ** (m / 2595.0) - 1.0)


_MEL_BANK_CACHE: dict[tuple, np.ndarray] = {}


def mel_filterbank(sr: int = SR, nfft: int = NFFT, n_mels: int = N_MELS,
                   fmin: float = FMIN, fmax: float = FMAX) -> np.ndarray:
    key = (sr, nfft, n_mels, fmin, fmax)
    if key in _MEL_BANK_CACHE:
        return _MEL_BANK_CACHE[key]
    mel_edges = np.linspace(_hz_to_mel(fmin), _hz_to_mel(fmax), n_mels + 2)
    hz_edges = _mel_to_hz(mel_edges)
    bin_freqs = np.fft.rfftfreq(nfft, d=1.0 / sr)
    bins = np.floor(hz_edges * nfft / sr).astype(np.int64)
    bins = np.clip(bins, 0, len(bin_freqs) - 1)
    bank = np.zeros((n_mels, len(bin_freqs)), dtype=np.float32)
    for m in range(n_mels):
        left, center, right = bins[m], bins[m + 1], bins[m + 2]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for k in range(left, center + 1):
            bank[m, k] = (k - left) / max(center - left, 1)
        for k in range(center + 1, right + 1):
            bank[m, k] = (right - k) / max(right - center, 1)
    _MEL_BANK_CACHE[key] = bank
    return bank


def frame_count(n_samples: int, hop: int = HOP, win: int = WIN) -> int:
    if n_samples < win:
        return 1
    return 1 + (n_samples - win) // hop


def frame_indices(n_samples: int, hop: int = HOP, win: int = WIN) -> np.ndarray:
    count = frame_count(n_samples, hop, win)
    return np.arange(count, dtype=np.int64) * hop


def mel_features(x: np.ndarray, sr: int = SR, hop: int = HOP, win: int = WIN,
                 n_mels: int = N_MELS, chunk: int = 2048) -> np.ndarray:
    """提取 log-mel 特征，形状 (T, n_mels)，帧 i 起点样本 i*hop。

    分块做 STFT，避免长音频上 (T, win)/(T, nfft) 临时数组推高峰值内存。
    """
    if len(x) == 0:
        return np.zeros((1, n_mels), dtype=np.float32)
    window = np.hanning(win).astype(np.float32)
    bank = mel_filterbank(sr, NFFT, n_mels)
    count = frame_count(len(x), hop, win)
    out = np.empty((count, n_mels), dtype=np.float32)
    sliding = np.lib.stride_tricks.sliding_window_view(x, win) if len(x) >= win else None
    for c0 in range(0, count, chunk):
        frame_starts = np.arange(c0, min(c0 + chunk, count), dtype=np.int64) * hop
        if sliding is not None:
            frames = np.ascontiguousarray(sliding[frame_starts])
        else:
            frames = np.pad(x, (0, win - len(x)))[None, :]
        spectrum = np.abs(np.fft.rfft(frames * window, n=NFFT, axis=1)).astype(np.float32)
        mel_energy = spectrum @ bank.T
        out[c0:c0 + len(frame_starts)] = np.log(np.maximum(mel_energy, 1e-8))
    return out


def frame_rms(x: np.ndarray, hop: int = HOP, win: int = WIN) -> np.ndarray:
    count = frame_count(len(x), hop, win)
    out = np.empty(count, dtype=np.float32)
    chunk = 4096
    sliding = np.lib.stride_tricks.sliding_window_view(x, win) if len(x) >= win else None
    for c0 in range(0, count, chunk):
        frame_starts = np.arange(c0, min(c0 + chunk, count), dtype=np.int64) * hop
        if sliding is not None:
            frames = np.ascontiguousarray(sliding[frame_starts])
        else:
            frames = np.pad(x, (0, win - len(x)))[None, :]
        out[c0:c0 + len(frame_starts)] = np.sqrt(
            np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12).astype(np.float32)
    return out


def onset_envelope(feat: np.ndarray) -> np.ndarray:
    """由 log-mel 正差分得到的帧级起音强度（已归一化到 0..1）。"""
    if len(feat) < 2:
        return np.zeros(len(feat), dtype=np.float32)
    diff = np.diff(feat, axis=0, prepend=feat[:1])
    flux = np.maximum(diff, 0.0).sum(axis=1)
    flux = flux - np.percentile(flux, 10)
    scale = np.percentile(flux, 95) + 1e-9
    return np.clip(flux / scale, 0.0, 1.0).astype(np.float32)


def cmvn_stats(feat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mu = feat.mean(axis=0).astype(np.float32)
    sd = feat.std(axis=0).astype(np.float32) + 1e-3
    return mu, sd


def standardize(feat: np.ndarray, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    return ((feat - mu) / sd).astype(np.float32)


def shape_normalize(feat: np.ndarray) -> np.ndarray:
    """逐帧去掉频带均值并做 L2 归一化，得到对响度/信道增益鲁棒的谱形向量。"""
    centered = feat - feat.mean(axis=1, keepdims=True)
    norm = np.linalg.norm(centered, axis=1, keepdims=True) + 1e-6
    return (centered / norm).astype(np.float32)


def frame_time(frame_index: int, hop: int = HOP, sr: int = SR) -> float:
    return frame_index * hop / sr
