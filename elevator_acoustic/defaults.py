"""Deterministic default scenario and analysis parameters."""

from __future__ import annotations

SAMPLE_RATE = 16_000
DEFAULT_DURATION_SAMPLES = 12 * SAMPLE_RATE

NOISE_TIERS = {
    "low": {"rms": 0.0022, "gust": 0.10, "description": "安静井道，仅弱稳态风声"},
    "medium": {"rms": 0.0055, "gust": 0.22, "description": "常见手机录音风噪与门机本底"},
    "high": {"rms": 0.0130, "gust": 0.45, "description": "强井道风噪与明显阵风起伏"},
}

DEFAULT_EVENTS = [
    {
        "event_type": "start_stop",
        "start_sample": int(0.80 * SAMPLE_RATE),
        "end_sample": int(2.10 * SAMPLE_RATE),
        "base_frequency_hz": 105.0,
        "rhythm_period_s": 0.0,
        "snr_db": 17.0,
    },
    {
        "event_type": "door_chime",
        "start_sample": int(2.80 * SAMPLE_RATE),
        "end_sample": int(3.34 * SAMPLE_RATE),
        "base_frequency_hz": 880.0,
        "rhythm_period_s": 0.36,
        "snr_db": 15.0,
    },
    {
        "event_type": "motor_whine",
        "start_sample": int(4.30 * SAMPLE_RATE),
        "end_sample": int(7.80 * SAMPLE_RATE),
        "base_frequency_hz": 430.0,
        "rhythm_period_s": 0.0,
        "snr_db": 14.0,
    },
    {
        "event_type": "impact",
        "start_sample": int(8.60 * SAMPLE_RATE),
        "end_sample": int(10.48 * SAMPLE_RATE),
        "base_frequency_hz": 1_800.0,
        "rhythm_period_s": 0.58,
        "snr_db": 18.0,
    },
]

DEFAULT_ANALYSIS = {
    "frame_length": 512,
    "hop_length": 256,
    "noise_window_seconds": 2.0,
    "noise_quantile": 0.20,
    "onset_margin_db": 7.5,
    "release_margin_db": 3.5,
    "minimum_activity_db": 3.0,
    "hangover_seconds": 0.16,
    "event_gap_seconds": 0.60,
    "flatness_gate": 0.14,
    "harmonicity_gate": 0.55,
    "high_energy_gate_db": 22.0,
    "envelope_smooth_frames": 3,
    "envelope_peak_prominence_db": 4.0,
    "envelope_peak_min_distance_seconds": 0.12,
    "transient_fluctuation_rate_hz": 1.2,
    "steady_min_duration_seconds": 0.55,
    "steady_max_envelope_span_db": 4.0,
    "match_tolerance_band": 0.22,
    "match_tolerance_period": 0.35,
    "match_tolerance_duration": 0.50,
}

DEFAULT_TEMPLATES = [
    {
        "template_id": "start_stop_v1",
        "event_type": "start_stop",
        "label_zh": "启停/加减速",
        "modulation_type": "transient",
        "reference": {
            "band_profile": [0.68, 0.24, 0.07, 0.01],
            "rhythm_period_s": 0.0,
            "duration_s": 1.30,
            "harmonicity": 0.34,
            "crest_db": 9.0,
            "modulation_rate_hz": 1.2,
        },
        "weights": {
            "band": 1.1,
            "period": 0.1,
            "duration": 0.65,
            "harmonicity": 0.25,
            "crest": 0.25,
            "rate": 0.4,
        },
    },
    {
        "template_id": "door_chime_v1",
        "event_type": "door_chime",
        "label_zh": "门机提示音",
        "modulation_type": "transient",
        "reference": {
            "band_profile": [0.05, 0.22, 0.62, 0.11],
            "rhythm_period_s": 0.36,
            "duration_s": 0.80,
            "harmonicity": 0.78,
            "crest_db": 8.0,
            "modulation_rate_hz": 3.0,
        },
        "weights": {
            "band": 1.0,
            "period": 0.85,
            "duration": 0.45,
            "harmonicity": 0.45,
            "crest": 0.15,
            "rate": 0.55,
        },
    },
    {
        "template_id": "motor_whine_v1",
        "event_type": "motor_whine",
        "label_zh": "稳态电机啸叫",
        "modulation_type": "steady",
        "reference": {
            "band_profile": [0.02, 0.34, 0.58, 0.06],
            "rhythm_period_s": 0.0,
            "duration_s": 3.50,
            "harmonicity": 0.82,
            "crest_db": 2.0,
            "modulation_rate_hz": 0.3,
        },
        "weights": {
            "band": 0.9,
            "period": 0.0,
            "duration": 0.65,
            "harmonicity": 0.85,
            "crest": 0.5,
            "rate": 0.9,
        },
    },
    {
        "template_id": "impact_rhythm_v1",
        "event_type": "impact",
        "label_zh": "敲击类瞬态异响",
        "modulation_type": "transient",
        "reference": {
            "band_profile": [0.01, 0.10, 0.39, 0.50],
            "rhythm_period_s": 0.58,
            "duration_s": 2.35,
            "harmonicity": 0.46,
            "crest_db": 12.0,
            "modulation_rate_hz": 1.7,
        },
        "weights": {
            "band": 1.15,
            "period": 1.0,
            "duration": 0.45,
            "harmonicity": 0.25,
            "crest": 0.55,
            "rate": 0.55,
        },
    },
]

