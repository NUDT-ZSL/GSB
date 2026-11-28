"""Shared constants for the deterministic audiobook mastering project."""

from __future__ import annotations

SCHEMA_VERSION = 1
DEFAULT_SEED = 20261129
DEFAULT_SAMPLE_RATE = 16_000
DEFAULT_FRAME_SIZE = 1_024
DEFAULT_HOP_SIZE = 256
DEFAULT_SPEECH_BAND_HZ = (300.0, 3_400.0)
DEFAULT_MASK_THRESHOLD_DB = 3.0
DEFAULT_DENSE_MASKED_RATIO = 0.18
DEFAULT_SEGMENT_SECONDS = 0.5
DEFAULT_LEAD_IN_SECONDS = 0.2
DEFAULT_CHAPTER_GAP_SECONDS = 0.15
DEFAULT_TAIL_SECONDS = 0.2
DEFAULT_LOUDNESS_TOLERANCE_DB = 0.35
DEFAULT_CAP_TOLERANCE_DB = 0.05
DEFAULT_SAFETY_MARGIN_DB = 0.30
DEFAULT_MAX_GAIN_SLOPE_DB_PER_S = 80.0
DEFAULT_RAMP_SECONDS = 0.04

MASKING_METRIC = "speech_band_power_excess_db"
LOUDNESS_METRIC = "active_speech_rms_dbfs"
ACCOMPANIMENT_METRIC = "processed_accompaniment_rms_dbfs"


def db_from_power(power):
    """Convert a non-negative power value to dB (``-120`` floor for zero)."""

    import numpy as np

    return 10.0 * np.log10(np.maximum(np.asarray(power, dtype=np.float64), 1e-12))


def db_from_amplitude(amplitude):
    """Convert a non-negative amplitude value to dBFS (``-120`` floor)."""

    import numpy as np

    return 20.0 * np.log10(np.maximum(np.asarray(amplitude, dtype=np.float64), 1e-6))


def amp_from_db(db):
    """Convert dBFS to a linear amplitude."""

    import numpy as np

    return np.power(10.0, np.asarray(db, dtype=np.float64) / 20.0)
