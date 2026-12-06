"""统一帧格上的 STFT、对数幅度谱与谐波能量特征。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .errors import FrameLengthMismatchError


@dataclass
class FrameGrid:
    sample_rate: int
    n_fft: int
    hop_length: int
    window: np.ndarray
    freq_bins: np.ndarray
    frame_times: np.ndarray
    n_frames: int

    @property
    def freq_resolution_hz(self) -> float:
        return self.sample_rate / self.n_fft

    @property
    def hop_s(self) -> float:
        return self.hop_length / self.sample_rate


def hann_window(n_fft: int) -> np.ndarray:
    return np.hanning(n_fft)  # 与 scipy.signal.windows.hann(..., sym=True) 一致


def make_grid(sample_rate: int, n_fft: int, hop_length: int,
              n_samples: int, window: str = "hann") -> FrameGrid:
    if n_fft <= 0 or hop_length <= 0 or hop_length > n_fft:
        raise FrameLengthMismatchError(
            f"STFT 帧参数非法: n_fft={n_fft}, hop={hop_length}",
            details={"n_fft": n_fft, "hop_length": hop_length},
        )
    if n_samples < n_fft:
        raise FrameLengthMismatchError(
            f"录音样本数 {n_samples} 少于 STFT 帧长 {n_fft}，无法构建帧格",
            details={"n_samples": n_samples, "n_fft": n_fft},
        )
    if window == "hann":
        win = hann_window(n_fft)
    else:
        win = np.ones(n_fft)
    n_frames = 1 + (n_samples - n_fft) // hop_length
    freq_bins = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    starts = np.arange(n_frames) * hop_length
    frame_times = (starts + n_fft / 2.0) / sample_rate
    return FrameGrid(sample_rate, n_fft, hop_length, win, freq_bins, frame_times, n_frames)


def stft(audio: np.ndarray, grid: FrameGrid) -> np.ndarray:
    """返回复数 STFT，形状 (freq_bins, frames)。"""

    n_fft = grid.n_fft
    hop = grid.hop_length
    n_frames = grid.n_frames
    audio = np.asarray(audio, dtype=np.float64)
    frame_index = (
        np.arange(n_fft)[None, :]
        + (np.arange(n_frames)[:, None] * hop)
    )
    frames = audio[frame_index] * grid.window[None, :]
    return np.fft.rfft(frames, n=n_fft, axis=1).T


def istft_ola(spectrum: np.ndarray, grid: FrameGrid, length: int) -> np.ndarray:
    """对 (F, T) 复数谱做重叠相加重建，长度截断为 ``length``。"""

    n_fft = grid.n_fft
    hop = grid.hop_length
    frames = np.fft.irfft(spectrum.T, n=n_fft, axis=1) * grid.window[None, :]
    reconstructed = np.zeros(length, dtype=np.float64)
    weight_sum = np.zeros(length, dtype=np.float64)
    window_power = grid.window ** 2
    for frame_index in range(spectrum.shape[1]):
        start = frame_index * hop
        end = start + n_fft
        if end > length:
            frames_part = frames[frame_index, : length - start]
            reconstructed[start:length] += frames_part
            weight_sum[start:length] += window_power[: length - start]
        else:
            reconstructed[start:end] += frames[frame_index]
            weight_sum[start:end] += window_power
    return reconstructed / np.maximum(weight_sum, 1e-12)


def log_magnitude(spectrum: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    """对数幅度谱 ``log(1 + |X|)``，形状 (F, T)。"""

    return np.log1p(np.abs(spectrum) + eps)


def harmonic_energy_map(magnitude: np.ndarray, max_k: int = 8) -> np.ndarray:
    """谐波能量特征图 H[f, t]。

    把频率槽 f 视为基频，累加其前 ``max_k`` 次谐波处的幅度平方能量
    （谐波频率按频率槽线性插值）。形状与幅度谱相同 (F, T)。
    """

    freq_count, frame_count = magnitude.shape
    bin_index = np.arange(freq_count, dtype=np.float64)
    harmonic_energy = np.zeros_like(magnitude)
    for k in range(1, max_k + 1):
        target_bin = k * bin_index
        valid = target_bin <= freq_count - 1
        if not np.any(valid):
            continue
        targets = target_bin[valid]
        low = np.floor(targets).astype(np.int64)
        high = np.minimum(low + 1, freq_count - 1)
        fraction = (targets - low)[:, None]
        interp = magnitude[low] * (1.0 - fraction) + magnitude[high] * fraction
        harmonic_energy[valid] += interp ** 2
    return harmonic_energy


def downsample_matrix(matrix: np.ndarray, max_rows: int, max_cols: int,
                      statistic: str = "mean") -> np.ndarray:
    """块平均/最大降采样，供诊断视图内嵌数据使用。"""

    rows, cols = matrix.shape
    row_step = max(1, int(np.ceil(rows / max_rows)))
    col_step = max(1, int(np.ceil(cols / max_cols)))
    trimmed = matrix[: (rows // row_step) * row_step, : (cols // col_step) * col_step]
    blocks = trimmed.reshape(trimmed.shape[0] // row_step, row_step,
                             trimmed.shape[1] // col_step, col_step)
    if statistic == "max":
        return blocks.max(axis=(1, 3))
    return blocks.mean(axis=(1, 3))
