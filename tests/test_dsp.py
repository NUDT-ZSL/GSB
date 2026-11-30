from __future__ import annotations

import numpy as np

from voice_forensics.audio import load_segment_audio
from voice_forensics.config import FeatureConfig
from voice_forensics.features import (
    SegmentCepstra,
    extract_raw_mfcc,
    normalize_and_embed,
)
from voice_forensics.vad import voice_activity_detection

from .conftest import SAMPLE_RATE, speech_signal


def _cepstra(signal: np.ndarray, segment_id: str, channel: str, config: FeatureConfig):
    loaded = load_segment_audio(
        samples=signal,
        sample_rate=SAMPLE_RATE,
        channels=1,
    )
    vad = voice_activity_detection(
        loaded.samples, loaded.sample_rate, config
    )
    mfcc = extract_raw_mfcc(
        loaded.samples, loaded.sample_rate, vad.active_mask, config
    )
    return (
        SegmentCepstra(
            segment_id=segment_id,
            channel=channel,
            cepstra=mfcc,
            cepstral_mean=np.mean(mfcc, axis=0),
        ),
        vad.effective_seconds,
    )


def test_vad_marks_short_clip_and_keeps_long_clip() -> None:
    config = FeatureConfig()
    short = speech_signal(duration=1.2, seed=1)
    long = speech_signal(duration=4.0, seed=2)
    loaded_short = load_segment_audio(
        samples=short, sample_rate=SAMPLE_RATE, channels=1
    )
    loaded_long = load_segment_audio(
        samples=long, sample_rate=SAMPLE_RATE, channels=1
    )
    short_vad = voice_activity_detection(
        loaded_short.samples, loaded_short.sample_rate, config
    )
    long_vad = voice_activity_detection(
        loaded_long.samples, loaded_long.sample_rate, config
    )
    assert short_vad.effective_seconds < config.min_voice_seconds
    assert long_vad.effective_seconds >= config.min_voice_seconds
    assert np.count_nonzero(long_vad.active_mask) > 0


def test_channel_mean_fallback_and_embedding_normalization() -> None:
    config = FeatureConfig()
    two_same_channel = [
        _cepstra(speech_signal(seed=1), "a1", "landline", config)[0],
        _cepstra(speech_signal(seed=2), "a2", "landline", config)[0],
    ]
    result = normalize_and_embed(two_same_channel, config=config)
    assert ("a1", "landline") in result
    assert not result[("a1", "landline")].used_global_channel_mean
    assert not result[("a2", "landline")].used_global_channel_mean
    assert result[("a1", "landline")].embedding.shape == (
        config.embedding_dim,
    )
    assert np.isclose(
        np.linalg.norm(result[("a1", "landline")].embedding), 1.0
    )

    single_channel = [
        _cepstra(speech_signal(seed=3), "b1", "mobile", config)[0],
        _cepstra(speech_signal(seed=4), "b2", "landline", config)[0],
    ]
    result = normalize_and_embed(single_channel, config=config)
    assert result[("b1", "mobile")].used_global_channel_mean
    assert result[("b2", "landline")].used_global_channel_mean


def test_resampling_and_crop_preserve_duration() -> None:
    signal = speech_signal(duration=3.0)
    loaded = load_segment_audio(
        samples=signal,
        sample_rate=SAMPLE_RATE,
        channels=1,
        start_time=0.25,
        end_time=2.25,
        target_sample_rate=16000,
    )
    assert loaded.sample_rate == 16000
    assert 1.95 <= loaded.duration_seconds <= 2.05
    assert np.all(np.isfinite(loaded.samples))
    assert np.max(np.abs(loaded.samples)) <= 1.0
    assert loaded.fingerprint
