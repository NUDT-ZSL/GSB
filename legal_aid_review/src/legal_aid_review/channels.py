"""Deterministic channel simulations.

* ``phone_narrowband``   : 300-3400 Hz telephone band with strong high-frequency
                           roll-off (attenuates plosive bursts), mu-law style
                           quantisation and line noise;
* ``desktop_mic``        : full-band desktop microphone with mild low-cut,
                           gentle high roll-off and room tone;
* ``network_compressed`` : compressed network return: bandwidth limit,
                           transform-coding style quantisation and codec noise.

All randomness comes from a caller-supplied ``np.random.Generator`` seeded per
recording, so repeated construction is byte-identical.
"""

from __future__ import annotations

import numpy as np


def _freq_shape_filter(x: np.ndarray, sr: int, points: list[tuple[float, float]],
                       rng: np.random.Generator | None = None,
                       ripple: float = 0.0) -> np.ndarray:
    """Apply a smooth magnitude response given as (frequency_hz, gain) points."""
    n = x.size
    fft_len = 1
    while fft_len < 2 * n:
        fft_len *= 2
    spectrum = np.fft.rfft(x, n=fft_len)
    freqs = np.fft.rfftfreq(fft_len, d=1.0 / sr)
    px = np.array([p[0] for p in points], dtype=np.float64)
    py = np.array([p[1] for p in points], dtype=np.float64)
    gain = np.interp(freqs, px, py)
    if ripple > 0.0 and rng is not None:
        gain *= 1.0 + ripple * np.sin(2.0 * np.pi * freqs / max(sr * 0.12, 1.0)
                                      + rng.uniform(0, 6.28))
    filtered = np.fft.irfft(spectrum * gain, n=fft_len)[:n]
    return filtered


def _add_noise(x: np.ndarray, sr: int, rng: np.random.Generator, rms_target: float,
               shape_points: list[tuple[float, float]] | None = None) -> np.ndarray:
    noise = rng.standard_normal(x.size)
    if shape_points is not None:
        noise = _freq_shape_filter(noise, sr, shape_points)
    current_rms = float(np.sqrt(np.mean(noise ** 2)) + 1e-12)
    return noise * (rms_target / current_rms)


def _mulaw_quantize(x: np.ndarray, levels: int = 256, mu: float = 255.0) -> np.ndarray:
    """G.711-style mu-law companding followed by uniform code quantisation."""
    mag = np.abs(x)
    sign = np.sign(x)
    compressed = sign * np.log1p(mu * mag) / np.log1p(mu)
    step = 2.0 / levels
    quantized = np.round(compressed / step) * step
    mag_q = (np.expm1(np.abs(quantized) * np.log1p(mu)) / mu)
    return np.sign(quantized) * mag_q


def simulate_phone(x: np.ndarray, sr: int, rng: np.random.Generator) -> np.ndarray:
    # 300 Hz high-pass, flat pass-band, gentle roll-off above 3.4 kHz with
    # strong attenuation of the 4-6 kHz region where alveolar/velar bursts live.
    points = [
        (0.0, 0.0), (120.0, 0.02), (220.0, 0.25), (300.0, 0.85),
        (400.0, 1.0), (2800.0, 1.0), (3400.0, 0.92), (3800.0, 0.62),
        (4200.0, 0.30), (4800.0, 0.12), (5600.0, 0.05), (8000.0, 0.03),
    ]
    y = _freq_shape_filter(x, sr, points, rng=rng, ripple=0.01)
    y = _mulaw_quantize(y, levels=256)
    line_noise = _add_noise(
        y, sr, rng, rms_target=0.0032,
        shape_points=[(0, 0), (200, 0.6), (1000, 1.0), (3400, 0.9), (4200, 0.2), (8000, 0.05)])
    y = y + line_noise
    y = np.tanh(y * 1.05) / np.tanh(1.05)
    return y.astype(np.float64)


def simulate_desktop_mic(x: np.ndarray, sr: int, rng: np.random.Generator) -> np.ndarray:
    points = [
        (0.0, 0.0), (50.0, 0.3), (80.0, 0.9), (120.0, 1.0),
        (3000.0, 1.02), (5000.0, 0.98), (6500.0, 0.9), (8000.0, 0.82),
    ]
    y = _freq_shape_filter(x, sr, points, rng=rng, ripple=0.008)
    room_noise = _add_noise(
        y, sr, rng, rms_target=0.0022,
        shape_points=[(0, 0.4), (200, 1.0), (1200, 0.8), (4000, 0.35), (8000, 0.15)])
    y = y + room_noise
    return y.astype(np.float64)


def simulate_network(x: np.ndarray, sr: int, rng: np.random.Generator) -> np.ndarray:
    # Compressed return channel: ~6.8 kHz bandwidth, transform-coding style
    # coarse quantisation and codec-shaped noise plus mild compression.
    points = [
        (0.0, 0.0), (60.0, 0.8), (120.0, 1.0), (5500.0, 1.0),
        (6200.0, 0.95), (6800.0, 0.55), (7300.0, 0.16), (8000.0, 0.03),
    ]
    y = _freq_shape_filter(x, sr, points, rng=rng, ripple=0.012)
    # Block transform coding approximation: 20 ms blocks, quantise spectral
    # magnitudes coarsely and reconstruct with the original phase.
    block = int(0.02 * sr)
    out = np.empty_like(y)
    for start in range(0, y.size, block):
        seg = y[start:start + block]
        if seg.size < 16:
            out[start:start + seg.size] = seg
            continue
        spec = np.fft.rfft(seg)
        mag = np.abs(spec)
        phase = np.angle(spec)
        mag_db = 20.0 * np.log10(mag + 1e-8)
        step_db = 3.5
        mag_q_db = np.round(mag_db / step_db) * step_db
        mag_q = 10.0 ** (mag_q_db / 20.0)
        recon = np.fft.irfft(mag_q * np.exp(1j * phase), n=seg.size)
        out[start:start + seg.size] = recon
    codec_noise = _add_noise(
        out, sr, rng, rms_target=0.0045,
        shape_points=[(0, 0.1), (500, 0.6), (2500, 1.0), (6000, 0.9), (7000, 0.4), (8000, 0.05)])
    out = out + codec_noise
    out = np.tanh(out * 1.3) / np.tanh(1.3)
    return out.astype(np.float64)


CHANNEL_FUNCS = {
    "phone_narrowband": simulate_phone,
    "desktop_mic": simulate_desktop_mic,
    "network_compressed": simulate_network,
}


def apply_channel(audio: np.ndarray, channel_id: str, sr: int,
                  rng: np.random.Generator) -> np.ndarray:
    if channel_id not in CHANNEL_FUNCS:
        raise KeyError(f"unknown channel type {channel_id!r}; "
                       f"declared channels: {sorted(CHANNEL_FUNCS)}")
    return CHANNEL_FUNCS[channel_id](audio, sr, rng)
