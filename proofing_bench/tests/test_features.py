import numpy as np

from proofing_bench import config as cfg
from proofing_bench.thermal_features import (
    align_timestamps,
    extract_thermal_channel,
)
from proofing_bench.texture_features import (
    LBP_LOOKUP,
    extract_texture_channel,
    lbp_histogram,
)


def test_lbp_histogram_normalized():
    frame = np.arange(256, dtype=np.uint8).reshape(16, 16)
    histogram = lbp_histogram(frame)
    assert histogram.shape == (cfg.LBP_BINS,)
    assert abs(histogram.sum() - 1.0) < 1e-12
    assert len(LBP_LOOKUP) == 2 ** cfg.LBP_POINTS


def test_texture_channel_dimensions(batches):
    present = next(
        batch for batch in batches if batch["meta"]["texture_present"]
    )
    result = extract_texture_channel(present["arrays"]["texture_frames"])
    assert not result["channel_missing"]
    assert result["vector"].shape == (cfg.TEXTURE_BLOCK_DIM,)
    assert result["summary"]["n_frames"] == cfg.DEFAULT_MINUTES
    assert result["raw_entropy"] > 0.0


def test_texture_missing_marker_not_zero_fill():
    result = extract_texture_channel(None)
    assert result["channel_missing"] is True
    assert result["vector"] is None
    assert result["raw_entropy"] is None


def test_thermal_channel_dimensions(batches):
    present = next(
        batch for batch in batches if batch["meta"]["thermal_present"]
    )
    result = extract_thermal_channel(
        present["arrays"]["thermal_frames"],
        present["arrays"]["ts_thermal"],
    )
    assert not result["channel_missing"]
    assert result["vector"].shape == (cfg.THERMAL_BLOCK_DIM,)
    assert result["raw_gradient"] >= 0.0


def test_thermal_missing_marker():
    result = extract_thermal_channel(None, None)
    assert result["channel_missing"] is True
    assert result["vector"] is None


def test_timestamp_alignment_within_tolerance():
    texture_ts = np.arange(10, dtype=float)
    thermal_ts = texture_ts + 0.1
    result = align_timestamps(texture_ts, thermal_ts, tolerance=0.25)
    assert result["aligned"] is True
    assert result["max_offset"] <= 0.25


def test_timestamp_misalignment_flagged():
    texture_ts = np.arange(10, dtype=float)
    thermal_ts = texture_ts + 1.5
    result = align_timestamps(texture_ts, thermal_ts, tolerance=0.25)
    assert result["aligned"] is False
    assert result["reason"] == "timestamp_offset_exceeds_tolerance"
