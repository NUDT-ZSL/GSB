import hashlib

import numpy as np

from proofing_bench import config as cfg
from proofing_bench.generator import generate_dataset


def _digest(batches):
    hasher = hashlib.sha256()
    for batch in batches:
        for name in sorted(batch["arrays"]):
            hasher.update(batch["arrays"][name].tobytes())
    return hasher.hexdigest()


def test_same_seed_byte_identical():
    first, manifest_first = generate_dataset(seed=123)
    second, manifest_second = generate_dataset(seed=123)
    assert _digest(first) == _digest(second)
    assert manifest_first == manifest_second


def test_different_seed_differs():
    first, _ = generate_dataset(seed=1)
    second, _ = generate_dataset(seed=2)
    assert _digest(first) != _digest(second)


def test_embedded_truth_present(batches):
    for batch in batches:
        meta = batch["meta"]
        assert meta["true_stage"] in cfg.STAGES
        assert meta["true_surface"] in cfg.SURFACE_STATES
        assert 0.0 < meta["true_texture_reliability"] <= 1.0
        assert 0.0 < meta["true_thermal_reliability"] <= 1.0


def test_contradiction_batches_present(batches):
    contradictions = [
        batch for batch in batches if batch["meta"]["contradiction"]
    ]
    assert len(contradictions) >= 1
    for batch in contradictions:
        meta = batch["meta"]
        assert cfg.STAGE_INDEX[meta["true_thermal_stage"]] > \
            cfg.STAGE_INDEX[meta["true_stage"]]
        assert meta["expected_conflict_view"] == "thermal"


def test_missing_and_misaligned_flags(batches):
    missing = [
        batch for batch in batches
        if not (batch["meta"]["texture_present"]
                and batch["meta"]["thermal_present"])
    ]
    misaligned = [
        batch for batch in batches if batch["meta"]["misaligned"]
    ]
    assert missing, "应包含视图缺损批次"
    assert misaligned, "应包含时间戳错位批次"
    for batch in missing:
        total_frames = (
            len(batch["arrays"]["texture_frames"])
            + len(batch["arrays"]["thermal_frames"])
        )
        assert total_frames == cfg.DEFAULT_MINUTES


def test_view_dtypes_and_shapes(batches):
    for batch in batches:
        arrays = batch["arrays"]
        if batch["meta"]["texture_present"]:
            assert arrays["texture_frames"].dtype == np.uint8
            assert arrays["texture_frames"].shape[1:] == (
                cfg.DEFAULT_IMAGE_SIZE, cfg.DEFAULT_IMAGE_SIZE,
            )
        if batch["meta"]["thermal_present"]:
            assert arrays["thermal_frames"].dtype == np.float32
