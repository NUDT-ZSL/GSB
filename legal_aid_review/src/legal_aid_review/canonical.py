"""Canonical standard-pronunciation references for each transcript.

The shipped parametric phoneme model (``phoneme_model``) is the tool's
standard pronunciation template.  For every batch text we render a neutral,
clean canonical reading with a fixed seed and run the same frontend and
speech-frame cepstral mean normalisation used by the analyzer.  The resulting
per-phone slot means are the context-matched standard templates used for the
phoneme deviation comparison.  This is offline and deterministic.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .features import FrameFeatures, compute_features
from .phoneme_model import NEUTRAL_SPEAKER
from .sample_builder import build_timeline
from .vad import detect_speech


def build_canonical_reference(text: str, sample_rate: int, frame_length: int,
                               frame_shift: int, n_mfcc: int, n_mels: int) -> dict[str, Any]:
    seed = 20261204 + (sum(ord(ch) for ch in text) % 100000)
    rng = np.random.default_rng(seed)
    config = {"sample_rate": sample_rate, "frame_shift_samples": frame_shift, "seed": 20261204}
    audio, spans, _pauses, _errors = build_timeline(text, config, NEUTRAL_SPEAKER, rng, [])
    feat = compute_features(audio, sample_rate, frame_length, frame_shift,
                            n_mfcc=n_mfcc, n_mels=n_mels, preemph=0.97)
    vad = detect_speech(feat.rms, frame_length, frame_shift)
    if vad.mask.any():
        mean = feat.mfcc[vad.mask].mean(axis=0, keepdims=True)
    else:
        mean = feat.mfcc.mean(axis=0, keepdims=True)
    cmf = feat.mfcc - mean
    grid: dict[int, tuple[int, int]] = {}
    for span in spans:
        f0 = int(span["start_sample"]) // frame_shift
        f1 = max(f0 + 1, int(span["end_sample"]) // frame_shift)
        grid[int(span["index"])] = (f0, f1)
    return {"cmf": cmf, "grid": grid, "centroid": feat.centroid, "rolloff": feat.rolloff}


def build_canonical_map(texts: list[str], sample_rate: int, frame_length: int,
                        frame_shift: int, n_mfcc: int, n_mels: int) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = {}
    for text in dict.fromkeys(texts):
        cache[text] = build_canonical_reference(
            text, sample_rate, frame_length, frame_shift, n_mfcc, n_mels)
    return cache
