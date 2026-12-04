"""Frame-level acoustic features and channel-group cepstral mean normalization.

All math is NumPy only.  Frame boundaries use the declared
``frame_length_samples`` / ``frame_shift_samples`` and frame ``t`` starts at
sample ``t * frame_shift``; this grid is shared with the constructor's phoneme
grid so alignment boundaries map directly to samples.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class FrameFeatures:
    recording_id: str
    sample_rate: int
    frame_length: int
    frame_shift: int
    n_frames: int
    frame_starts: np.ndarray      # (T,) start sample of each frame
    mfcc: np.ndarray              # (T, n_mfcc) raw MFCC
    mfcc_cmn: np.ndarray          # (T, n_mfcc) after channel-group CMN
    centroid: np.ndarray          # (T,) normalized spectral centroid (0..1 of Nyquist)
    rolloff: np.ndarray           # (T,) normalized 85% roll-off frequency
    zcr: np.ndarray               # (T,) zero-crossing rate
    rms: np.ndarray               # (T,) frame RMS

    def frame_vector(self) -> np.ndarray:
        """Fixed-dimension per-frame feature vector used for pooling."""
        return np.concatenate(
            [self.mfcc_cmn,
             self.centroid[:, None],
             self.rolloff[:, None],
             self.zcr[:, None]], axis=1)


def frame_starts(n_samples: int, frame_length: int, frame_shift: int) -> np.ndarray:
    if frame_length <= 0 or frame_shift <= 0:
        raise ValueError("frame_length and frame_shift must be positive")
    last_start = n_samples - frame_length
    if last_start < 0:
        return np.array([], dtype=np.int64)
    return np.arange(0, last_start + 1, frame_shift, dtype=np.int64)


def build_frames(x: np.ndarray, frame_length: int, frame_shift: int) -> np.ndarray:
    """Return ``(T, frame_length)`` framed samples (no window applied)."""
    starts = frame_starts(x.size, frame_length, frame_shift)
    if starts.size == 0:
        return np.zeros((0, frame_length), dtype=x.dtype)
    return np.stack([x[s:s + frame_length] for s in starts])


def mel_filterbank(sample_rate: int, n_fft: int, n_mels: int = 26,
                   fmin: float = 50.0, fmax: float | None = None) -> np.ndarray:
    """Triangular HTK-style mel filter bank, shape ``(n_mels, n_fft//2+1)``."""
    if fmax is None:
        fmax = sample_rate / 2.0 * 0.98

    def hz_to_mel(f: float) -> float:
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel_to_hz(m: float) -> float:
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    mel_points = np.linspace(hz_to_mel(fmin), hz_to_mel(fmax), n_mels + 2)
    hz_points = mel_to_hz(mel_points)
    bin_freqs = np.linspace(0.0, sample_rate / 2.0, n_fft // 2 + 1)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for m in range(1, n_mels + 1):
        left, center, right = hz_points[m - 1], hz_points[m], hz_points[m + 1]
        for j, f in enumerate(bin_freqs):
            if left <= f <= center and center > left:
                fb[m - 1, j] = (f - left) / (center - left)
            elif center < f <= right and right > center:
                fb[m - 1, j] = (right - f) / (right - center)
    return fb


def dct_matrix(n_input: int, n_output: int) -> np.ndarray:
    """Orthonormal DCT-II matrix mapping log-mel energies to cepstral coefficients."""
    k = np.arange(n_output)[:, None]
    j = np.arange(n_input)[None, :]
    matrix = np.cos(np.pi * k * (2.0 * j + 1.0) / (2.0 * n_input))
    matrix[0, :] *= np.sqrt(1.0 / n_input)
    matrix[1:, :] *= np.sqrt(2.0 / n_input)
    return matrix


def compute_features(x: np.ndarray, sample_rate: int, frame_length: int,
                     frame_shift: int, n_mfcc: int = 13, n_mels: int = 26,
                     preemph: float = 0.97, rolloff_percent: float = 0.85) -> FrameFeatures:
    x = np.asarray(x, dtype=np.float64)
    if x.size < frame_length:
        raise ValueError(
            f"recording too short for one frame: {x.size} samples < frame_length {frame_length}")

    emphasized = np.empty_like(x)
    emphasized[0] = x[0]
    emphasized[1:] = x[1:] - preemph * x[:-1]

    frames = build_frames(emphasized, frame_length, frame_shift)
    raw_frames = build_frames(x, frame_length, frame_shift)
    n_frames = frames.shape[0]
    window = 0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(frame_length) / frame_length)
    windowed = frames * window[None, :]

    n_fft = 1
    while n_fft < frame_length:
        n_fft *= 2
    spectrum = np.fft.rfft(windowed, n=n_fft, axis=1)
    magnitude = np.abs(spectrum)
    power = magnitude ** 2
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)

    fb = mel_filterbank(sample_rate, n_fft, n_mels)
    mel_energy = power @ fb.T
    log_mel = np.log(mel_energy + 1e-10)
    dct = dct_matrix(n_mels, n_mfcc)
    mfcc = log_mel @ dct.T

    rms = np.sqrt(np.mean(raw_frames ** 2, axis=1) + 1e-12)
    zcr = np.mean(np.abs(np.diff(np.sign(raw_frames), axis=1)) > 0, axis=1)

    total_energy = power.sum(axis=1) + 1e-12
    centroid = (power * freqs[None, :]).sum(axis=1) / total_energy
    cum_energy = np.cumsum(power, axis=1)
    rolloff = np.empty(n_frames)
    target = rolloff_percent * total_energy
    for t in range(n_frames):
        idx = int(np.searchsorted(cum_energy[t], target[t]))
        idx = min(idx, freqs.size - 1)
        rolloff[t] = freqs[idx]

    starts = frame_starts(x.size, frame_length, frame_shift)
    return FrameFeatures(
        recording_id="", sample_rate=sample_rate, frame_length=frame_length,
        frame_shift=frame_shift, n_frames=n_frames, frame_starts=starts,
        mfcc=mfcc, mfcc_cmn=mfcc.copy(),
        centroid=centroid / (sample_rate / 2.0),
        rolloff=rolloff / (sample_rate / 2.0),
        zcr=zcr, rms=rms,
    )


def apply_channel_cmn(features: dict[str, FrameFeatures],
                       channel_of: dict[str, str]) -> dict[str, np.ndarray]:
    """Subtract the per-channel-group mean MFCC from every frame.

    ``features`` maps recording id -> FrameFeatures; ``channel_of`` maps
    recording id -> declared channel id.  Returns the group mean vectors keyed
    by channel id (also stored on each FrameFeatures.mfcc_cmn).
    """
    groups: dict[str, list[np.ndarray]] = {}
    for rec_id, feat in features.items():
        channel = channel_of[rec_id]
        groups.setdefault(channel, []).append(feat.mfcc)
    group_means: dict[str, np.ndarray] = {}
    for channel, mats in groups.items():
        stacked = np.concatenate(mats, axis=0)
        group_means[channel] = stacked.mean(axis=0)
    for rec_id, feat in features.items():
        feat.mfcc_cmn = feat.mfcc - group_means[channel_of[rec_id]][None, :]
    return group_means


def utterance_centered(mfcc: np.ndarray) -> np.ndarray:
    """Subtract the recording's own mean cepstral vector (for phone models)."""
    return mfcc - mfcc.mean(axis=0, keepdims=True)
