from __future__ import annotations

from pathlib import Path

from tunnel_qc.metrics import compute_window_table
from tunnel_qc.selfcheck import compare_window_ssim
from tunnel_qc.validation import compose_reference, validate_dataset


def test_every_window_ssim_matches_independent_implementation(data_dir: Path, cfg):
    dataset, report = validate_dataset(data_dir, cfg)
    assert dataset is not None and report["status"] == "accepted"
    reference = compose_reference(dataset)
    rows = compute_window_table(dataset.panorama, reference, cfg)
    check = compare_window_ssim(dataset.panorama, reference, rows, cfg)
    assert check["status"] == "pass"
    assert check["windows_compared"] == len(rows)
    assert check["max_abs_ssim_difference"] <= 1e-7

