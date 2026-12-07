"""NumPy signal-processing primitives used by segmentation and transcription.

Everything here is deterministic and runs offline on mono float waveforms.
"""

from __future__ import annotations

import numpy as np

EPS = 1e-12


def frame_signal(x: np.ndarray, frame_len: int, frame_shift: int) -> np.ndarray:
    """Split a mono signal into overlapping fixed-length frames.

    Returns an array of shape ``(n_frames, frame_len)``. Trailing samples that
    do not fill a full frame are dropped (callers keep the original sample
    timeline via frame index * frame_shift).
    """
    x = np.asarray(x, dtype=np.float64)
    if x.size < frame_len:
        return np.empty((0, frame_len), dtype=np.float64)
    n_frames = 1 + (x.size - frame_len) // frame_shift
    strides = (frame_shift * x.strides[0], x.strides[0])
    return np.lib.stride_tricks.as_strided(
        x, shape=(n_frames, frame_len), strides=strides, writeable=False
    )


def frame_energy(frames: np.ndarray) -> np.ndarray:
    """Short-time energy (sum of squared samples) per frame."""
    return np.sum(frames * frames, axis=1)


def frame_rms(frames: np.ndarray) -> np.ndarray:
    return np.sqrt(np.mean(frames * frames, axis=1) + EPS)


def frame_zcr(frames: np.ndarray) -> np.ndarray:
    """Zero-crossing rate per frame in ``[0, 1]``."""
    if frames.size == 0:
        return np.empty(0, dtype=np.float64)
    signs = np.sign(frames)
    crossings = np.count_nonzero(np.diff(signs, axis=1) != 0, axis=1)
    return crossings / max(1, frames.shape[1] - 1)


def log_energy_db(energy: np.ndarray) -> np.ndarray:
    """10*log10 of frame energy; values are relative dB-like features."""
    return 10.0 * np.log10(np.maximum(energy, EPS))


def spectral_flatness(frames: np.ndarray, fft_size: int = 1024) -> np.ndarray:
    """Per-frame spectral flatness of the magnitude/power spectrum.

    Values near 1 mean a noise-like flat spectrum; values near 0 mean a
    tonal/harmonic spectrum. Computed with NumPy's FFT only.
    """
    if frames.size == 0:
        return np.empty(0, dtype=np.float64)
    window = np.hanning(frames.shape[1])
    spectrum = np.fft.rfft(frames * window, n=fft_size, axis=1)
    power = (spectrum.real ** 2 + spectrum.imag ** 2) + EPS
    geo_mean = np.exp(np.mean(np.log(power), axis=1))
    arith_mean = np.mean(power, axis=1)
    return np.clip(geo_mean / arith_mean, 0.0, 1.0)


def sliding_quantile_floor(
    values_db: np.ndarray,
    window_frames: int,
    quantile: float,
    warmup_frames: int,
) -> np.ndarray:
    """Trailing sliding-history quantile noise-floor estimate.

    For frame ``i`` the quantile is taken over ``[max(0, i-window+1), i]``.
    During the short warm-up the expanding history is used, which keeps the
    estimate stable before a full window of background history is available.
    """
    n = values_db.shape[0]
    floor = np.empty(n, dtype=np.float64)
    for i in range(n):
        lo = max(0, i - window_frames + 1)
        history = values_db[lo : i + 1]
        if i < warmup_frames and history.size > 1:
            # Expand toward a robust low quantile instead of the first sample.
            floor[i] = float(np.quantile(history, quantile))
        else:
            floor[i] = float(np.quantile(history, quantile))
    return floor


def block_rms_envelope(x: np.ndarray, block_samples: int) -> tuple[np.ndarray, np.ndarray]:
    """Non-overlapping block RMS envelope.

    Returns ``(rms, block_start_samples)``; the final partial block is
    included when it is non-empty.
    """
    n = x.shape[0]
    starts = np.arange(0, n, block_samples)
    rms = np.empty(starts.shape[0], dtype=np.float64)
    for idx, start in enumerate(starts):
        block = x[start : start + block_samples]
        rms[idx] = float(np.sqrt(np.mean(block * block) + EPS))
    return rms, starts


def estimate_segment_snr_db(
    energy: np.ndarray,
    floor_db: np.ndarray,
    frame_shift: int,
    start_sample: int,
    end_sample: int,
) -> float:
    """Estimate segment SNR from frame energy and the noise-floor track.

    Speech power is the mean frame energy over the segment minus the local
    quantile floor power; noise power is the floor power itself.
    """
    n_frames = energy.shape[0]
    f0 = max(0, int(start_sample // frame_shift))
    f1 = min(n_frames, int(np.ceil(end_sample / frame_shift)) + 1)
    if f1 <= f0:
        f0, f1 = 0, n_frames
    seg_energy = energy[f0:f1]
    floor_power = np.power(10.0, floor_db[f0:f1] / 10.0)
    noise_power = float(np.mean(floor_power))
    speech_power = max(float(np.mean(seg_energy)) - noise_power, EPS)
    return float(10.0 * np.log10(speech_power / max(noise_power, EPS)))


def segment_local_snr_db(
    energy: np.ndarray,
    frame_start: int,
    frame_end: int,
    noise_quantile: float = 0.2,
) -> float:
    """Segment-local SNR from a low quantile of frame energy.

    The low quantile approximates the background (room tone plus any local
    noise bed) inside the segment span, so segments with added site noise get
    a low SNR even when the global sliding floor is still dominated by older
    clean history.
    """
    seg_energy = energy[frame_start : frame_end + 1]
    if seg_energy.size == 0:
        return 0.0
    noise_power = max(float(np.quantile(seg_energy, noise_quantile)), EPS)
    speech_power = max(float(np.mean(seg_energy)) - noise_power, EPS)
    return float(10.0 * np.log10(speech_power / noise_power))


def estimate_f0_autocorr(
    x: np.ndarray, sample_rate: int, f_min: float = 70.0, f_max: float = 400.0
) -> float:
    """Estimate median-ish fundamental frequency via autocorrelation peak."""
    if x.size < sample_rate // 10:
        return 0.0
    x = x - np.mean(x)
    if np.sqrt(np.mean(x * x)) < 1e-4:
        return 0.0
    # Low-pass with a short moving average so codebook marker tones above
    # ~500 Hz do not hijack the autocorrelation pitch peak.
    lp_taps = max(4, int(sample_rate // 500))
    if x.size >= lp_taps:
        x = np.convolve(x, np.ones(lp_taps) / lp_taps, mode="same")
    # Use a centered window of at most 40 ms for speed/stability.
    win = min(x.size, int(0.04 * sample_rate))
    center = x.size // 2
    segment = x[max(0, center - win // 2) : center + win // 2]
    segment = segment * np.hanning(segment.shape[0])
    ac = np.correlate(segment, segment, mode="full")[segment.shape[0] - 1 :]
    min_lag = int(sample_rate / f_max)
    max_lag = min(ac.shape[0] - 1, int(sample_rate / f_min))
    if max_lag <= min_lag:
        return 0.0
    peak_lag = min_lag + int(np.argmax(ac[min_lag:max_lag]))
    if ac[peak_lag] <= 0:
        return 0.0
    return float(sample_rate / peak_lag)
