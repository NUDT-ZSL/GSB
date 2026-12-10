"""业务要求 3、8：样例形态、缺测处理与参考覆盖元数据。"""

import math

import torch

from elevator_audit.data import build_sample_dataset, preprocess


def test_dataset_covers_required_length_forms():
    batch = build_sample_dataset(scale=1)
    lengths = batch.lengths.tolist()
    assert 0 in lengths                      # 空序列
    assert 1 in lengths                      # 仅一步
    assert any(2 <= length < 100 for length in lengths)   # 数十步
    assert any(length >= 100 for length in lengths)       # 数百步
    assert batch.missing.any()               # 存在缺测


def test_high_missing_sequence_present():
    batch = build_sample_dataset(scale=1)
    ratios = [
        batch.missing[i].sum().item() / length
        for i, length in enumerate(batch.lengths.tolist())
        if length > 0
    ]
    assert max(ratios) >= 0.5


def test_preprocess_fills_nan_and_adds_observation_flags():
    batch = build_sample_dataset(scale=1)
    x = preprocess(batch)
    assert not torch.isnan(x).any()
    flags = x[..., 3:]
    assert set(torch.unique(flags).tolist()).issubset({0.0, 1.0})
    invalid = ~batch.valid
    assert bool((flags[invalid] == 0).all())


def test_reference_coverage_metadata(reference):
    coverage = reference["metadata"]["coverage"]
    assert coverage["sequence_count"] == 10
    assert coverage["length_forms"]["empty"] >= 1
    for channel_stats in coverage["input_ranges"].values():
        assert all(math.isfinite(v) for v in channel_stats.values() if v is not None)


def test_reference_artifacts_reload_identical(cfg, tmp_path):
    from elevator_audit.reference import generate_reference, load_reference

    first = generate_reference(cfg, scale=1, out_dir=str(tmp_path))
    second = load_reference(cfg, scale=1, out_dir=str(tmp_path))
    assert torch.equal(first["preds"], second["preds"])
    assert first["metadata"]["model_fingerprint"] == second["metadata"]["model_fingerprint"]
