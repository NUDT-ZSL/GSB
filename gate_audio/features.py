"""逐帧特征：梅尔频谱、短时能量包络、频谱平稳度与质心。

帧长 / 帧移固定，帧时间轴（帧中心秒）在录音与日志交叉验证中统一使用。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class FrameConfig:
    sample_rate: int = 16000
    frame_length: int = 1024
    hop: int = 256
    n_mels: int = 40
    fmin: float = 40.0
    fmax: float = 0.0

    @property
    def hop_s(self) -> float:
        return self.hop / self.sample_rate


@dataclass
class FeatureSequence:
    cfg: FrameConfig
    times: np.ndarray
    energy_db: np.ndarray
    log_mel: np.ndarray
    flatness: np.ndarray
    centroid_hz: np.ndarray
    band_ratio_db: np.ndarray

    @property
    def n_frames(self) -> int:
        return int(self.times.shape[0])

    def frame_of_time(self, t_s: float) -> int:
        return int(np.clip(round(t_s / self.cfg.hop_s), 0, self.n_frames - 1))

    def frame_of_sample(self, sample: int) -> int:
        return self.frame_of_time(sample / self.cfg.sample_rate)

    def sample_of_frame(self, frame: int) -> int:
        return int(round(frame * self.cfg.hop))


def _hz_to_mel(f: np.ndarray) -> np.ndarray:
    return 2595.0 * np.log10(1.0 + f / 700.0)


def _mel_to_hz(m: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (m / 2595.0) - 1.0)


def mel_filterbank(cfg: FrameConfig) -> np.ndarray:
    fmax = cfg.fmax if cfg.fmax > 0 else cfg.sample_rate / 2.0
    n_fft = cfg.frame_length
    freqs = np.fft.rfftfreq(n_fft, 1.0 / cfg.sample_rate)
    mel_pts = np.linspace(_hz_to_mel(cfg.fmin), _hz_to_mel(fmax), cfg.n_mels + 2)
    hz_pts = _mel_to_hz(mel_pts)
    fb = np.zeros((cfg.n_mels, freqs.shape[0]))
    for i in range(cfg.n_mels):
        left, center, right = hz_pts[i], hz_pts[i + 1], hz_pts[i + 2]
        up = (freqs - left) / max(center - left, 1e-9)
        down = (right - freqs) / max(right - center, 1e-9)
        fb[i] = np.maximum(0.0, np.minimum(up, down))
    return fb


def compute_features(signal: np.ndarray, cfg: FrameConfig) -> FeatureSequence:
    n = signal.shape[0]
    n_frames = max(1, 1 + (n - cfg.frame_length) // cfg.hop)
    idx = np.arange(cfg.frame_length)[None, :] + cfg.hop * np.arange(n_frames)[:, None]
    frames = signal[idx] * np.hanning(cfg.frame_length)[None, :]
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    energy = np.mean(frames ** 2, axis=1)
    energy_db = 10.0 * np.log10(energy + 1e-12)
    fb = mel_filterbank(cfg)
    log_mel = np.log10(power @ fb.T + 1e-12)
    geo = np.exp(np.mean(np.log(power + 1e-12), axis=1))
    arith = np.mean(power + 1e-12, axis=1)
    flatness = geo / arith
    freqs = np.fft.rfftfreq(cfg.frame_length, 1.0 / cfg.sample_rate)
    centroid = (power * freqs[None, :]).sum(axis=1) / (power.sum(axis=1) + 1e-12)
    lo_band = (freqs >= 40.0) & (freqs < 500.0)
    hi_band = (freqs >= 800.0) & (freqs < 4000.0)
    band_ratio = 10.0 * np.log10(
        power[:, hi_band].sum(axis=1) / (power[:, lo_band].sum(axis=1) + 1e-18) + 1e-12)
    times = (np.arange(n_frames) * cfg.hop + cfg.frame_length / 2.0) / cfg.sample_rate
    return FeatureSequence(cfg, times, energy_db, log_mel, flatness, centroid, band_ratio)
