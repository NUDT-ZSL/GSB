"""Independent simplified voiceprint reference scorer (requirement 6).

This is a deliberately separate, minimal baseline: its own framing, mel
filterbank and DCT implementation, mean-pooled MFCC over energy-detected speech
frames and plain L2 cosine.  It performs **no** channel-group CMN and no
whitening/statistics beyond L2 normalisation, so its scores expose the raw
channel shift that the compensated pipeline removes.

It is intentionally not imported by the main embedding path; the report
compares its pair ordering and verdict disagreements against the main scorer.
"""

from __future__ import annotations

import numpy as np


def _simple_mel_fb(sr: int, n_fft: int, n_mels: int = 24) -> np.ndarray:
    def m2h(m: float) -> float:
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    def h2m(f: float) -> float:
        return 2595.0 * np.log10(1.0 + f / 700.0)

    lows = m2h(np.linspace(h2m(60.0), h2m(sr / 2 * 0.98), n_mels + 2))
    bins = np.linspace(0.0, sr / 2, n_fft // 2 + 1)
    fb = np.zeros((n_mels, n_fft // 2 + 1))
    for m in range(1, n_mels + 1):
        l, c, r = lows[m - 1], lows[m], lows[m + 1]
        for j, f in enumerate(bins):
            if l <= f <= c:
                fb[m - 1, j] = (f - l) / max(c - l, 1e-9)
            elif c < f <= r:
                fb[m - 1, j] = (r - f) / max(r - c, 1e-9)
    return fb


def _simple_mfcc_mean(x: np.ndarray, sr: int, frame_length: int,
                     frame_shift: int, n_mfcc: int = 12) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    x = np.concatenate(([x[0]], x[1:] - 0.97 * x[:-1]))
    starts = np.arange(0, x.size - frame_length + 1, frame_shift)
    frames = np.stack([x[s:s + frame_length] for s in starts])
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame_length) / frame_length)
    n_fft = 1 << (frame_length - 1).bit_length()
    spec = np.abs(np.fft.rfft(frames * window, n=n_fft, axis=1)) ** 2
    fb = _simple_mel_fb(sr, n_fft, 24)
    log_mel = np.log(spec @ fb.T + 1e-8)
    k = np.arange(n_mfcc)[:, None]
    j = np.arange(24)[None, :]
    dct = np.cos(np.pi * k * (2 * j + 1) / 48.0)
    mfcc = log_mel @ dct.T
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    floor = np.percentile(rms, 15)
    speech = rms > max(0.012, floor * 4.0)
    if not speech.any():
        speech = np.ones_like(rms, dtype=bool)
    vec = mfcc[speech].mean(axis=0)
    return vec / (np.linalg.norm(vec) + 1e-12)


def reference_cosine_matrix(audio_by_id: dict[str, tuple[int, np.ndarray]],
                            frame_length: int, frame_shift: int
                            ) -> tuple[list[str], np.ndarray]:
    """Return ``(ids, cosine_matrix)`` for the uncompensated baseline."""
    ids = list(audio_by_id.keys())
    vectors = []
    for rid in ids:
        sr, audio = audio_by_id[rid]
        vectors.append(_simple_mfcc_mean(audio, sr, frame_length, frame_shift))
    emb = np.stack(vectors, axis=0)
    return ids, emb @ emb.T


def spearman_rank_correlation(x: np.ndarray, y: np.ndarray) -> float:
    """Spearman rho between two score vectors (average ranks for ties)."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)

    def ranks(values: np.ndarray) -> np.ndarray:
        order = np.argsort(values, kind="mergesort")
        sorted_vals = values[order]
        ranks_sorted = np.empty(values.size)
        i = 0
        while i < values.size:
            j = i + 1
            while j < values.size and sorted_vals[j] == sorted_vals[i]:
                j += 1
            ranks_sorted[i:j] = (i + j - 1) / 2.0 + 1.0  # average rank (1-based)
            i = j
        out = np.empty(values.size)
        out[order] = ranks_sorted
        return out

    rx, ry = ranks(x), ranks(y)
    rx = rx - rx.mean()
    ry = ry - ry.mean()
    denom = float(np.sqrt((rx ** 2).sum() * (ry ** 2).sum()))
    if denom < 1e-12:
        return 0.0
    return float((rx * ry).sum() / denom)
