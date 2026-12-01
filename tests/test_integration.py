from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from pollen_batch.cli import main
from pollen_batch.runner import run_batch

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples.json"
CONFIG = ROOT / "config" / "run_config.json"


def test_fixture_batch_is_exact_and_budget_selection_is_reported() -> None:
    result = run_batch(SAMPLES, CONFIG)
    report = result.report
    consistency = report["consistency_report"]
    assert consistency["policy"] == "bitwise_exact_no_tolerance"
    assert consistency["all_exact"] is True
    assert consistency["max_abs_diff"] == 0.0
    assert consistency["max_rel_diff"] == 0.0
    assert consistency["max_segment_abs_diff"] == 0.0

    registry = report["sample_registry"]
    rejected = [item for item in registry if item["status"] == "rejected"]
    assert {item["error_codes"][0] for item in rejected} == {
        "LENGTH_MISMATCH",
        "MASK_LENGTH_MISMATCH",
        "NEGATIVE_COUNT",
    }
    assert len(registry) == 11

    long_sample_selections = []
    for budget in report["budgets"]:
        entry = next(
            sample
            for sample in budget["samples"]
            if sample["sample_id"] == "core_long_90000"
        )
        long_sample_selections.append(entry["selection"])

    assert [selection["chunk_size"] for selection in long_sample_selections[:3]] == [
        65536,
        65536,
        32768,
    ]
    assert long_sample_selections[3]["chunk_size"] == 16384
    assert long_sample_selections[4]["status"] == "infeasible"
    assert long_sample_selections[4]["reason_code"] == "MEMORY_BUDGET_INFEASIBLE"
    for selection in long_sample_selections[:4]:
        assert selection["memory_estimate"]["peak_bytes"] <= selection["budget_bytes"]

    short_entry = next(
        sample
        for sample in report["budgets"][0]["samples"]
        if sample["sample_id"] == "core_short_37"
    )
    assert short_entry["selection"]["chunk_size"] == 37
    assert short_entry["selection"]["clamped_to_length"] is True


def test_fixture_arrays_match_serial_reference_and_counts() -> None:
    result = run_batch(SAMPLES, CONFIG)
    report = result.report
    arrays = result.arrays

    for sample in report["samples"]:
        key = sample["array_key"]
        baseline = arrays[f"baseline_{key}_prefix"]
        assert arrays[f"min_{key}_prefix"].tobytes() == baseline.tobytes()
        assert arrays[f"max_{key}_prefix"].tobytes() == baseline.tobytes()
        assert np.array_equal(
            arrays[f"baseline_{key}_segments"],
            arrays[f"min_{key}_segments"],
        )
        total = sample["serial_reference"]["total_valid_count"]
        segment_sum = math.fsum(
            float(value) for value in arrays[f"baseline_{key}_segments"]
        )
        assert segment_sum == total
        assert sample["serial_reference"]["segment_sum_equals_total_valid_count"] is True

    zero_sample = next(
        sample for sample in report["samples"] if sample["sample_id"] == "core_zero_valid_500"
    )
    zero_prefix = arrays[f"baseline_{zero_sample['array_key']}_prefix"]
    assert np.array_equal(zero_prefix, np.zeros_like(zero_prefix))
    zero_segments = arrays[f"baseline_{zero_sample['array_key']}_segments"]
    assert np.array_equal(zero_segments, np.zeros_like(zero_segments))


def test_cli_writes_report_and_npz(tmp_path: Path) -> None:
    output_dir = tmp_path / "result"
    exit_code = main(
        [
            "--samples",
            str(SAMPLES),
            "--config",
            str(CONFIG),
            "--output-dir",
            str(output_dir),
            "--quiet",
        ]
    )
    assert exit_code == 0
    report = json.loads((output_dir / "report.json").read_text(encoding="utf-8"))
    arrays = np.load(output_dir / "arrays.npz")
    assert report["consistency_report"]["all_exact"] is True
    assert arrays["baseline_s06_prefix"].shape == (90000,)
