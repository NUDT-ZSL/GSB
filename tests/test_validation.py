from __future__ import annotations

import json
from pathlib import Path

from pollen_batch.config import load_config
from pollen_batch.loader import load_samples


def test_invalid_samples_are_rejected_and_valid_sample_survives(tmp_path: Path) -> None:
    document = {
        "samples": [
            {
                "sample_id": "good",
                "length": 4,
                "counts": [1, 2, 3, 4],
                "valid_mask": [True, False, True, True],
            },
            {
                "sample_id": "bad_length",
                "length": 5,
                "counts": [1, 2, 3, 4],
                "valid_mask": [True, False, True, True],
            },
            {
                "sample_id": "bad_mask",
                "length": 4,
                "counts": [1, 2, 3, 4],
                "valid_mask": [True, False, True],
            },
            {
                "sample_id": "negative",
                "length": 4,
                "counts": [1, -2, 3, 4],
                "valid_mask": [True, False, True, True],
            },
        ]
    }
    path = tmp_path / "samples.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    samples, errors, metadata = load_samples(path)

    assert [record.sample_id for record in samples] == ["good"]
    codes = [record.code for record in errors]
    assert "LENGTH_MISMATCH" in codes
    assert "MASK_LENGTH_MISMATCH" in codes
    assert "NEGATIVE_COUNT" in codes
    assert all(record.sample_id is not None for record in errors)
    assert any(record.field == "counts[1]" for record in errors)
    assert metadata["_source_count"] == 4


def test_invalid_config_entries_are_structured(tmp_path: Path) -> None:
    document = {
        "chunk_sizes": [64, 0, 512],
        "memory_budgets_bytes": [1024, -1, 4096],
        "segment_width": 100,
        "fixed_overhead_bytes": 128,
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    config, errors = load_config(path)
    assert config is not None
    assert config.chunk_sizes == (64, 512)
    assert config.memory_budgets_bytes == (1024, 4096)
    assert {record.code for record in errors} == {
        "CHUNK_CANDIDATE_INVALID",
        "MEMORY_BUDGET_INVALID",
    }
    assert {record.field for record in errors} == {
        "chunk_sizes[1]",
        "memory_budgets_bytes[1]",
    }


def test_empty_config_lists_are_rejected_with_errors(tmp_path: Path) -> None:
    document = {
        "chunk_sizes": [],
        "memory_budgets_bytes": [],
        "segment_width": 100,
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    config, errors = load_config(path)
    assert config is None
    assert {record.code for record in errors} == {
        "CHUNK_CANDIDATES_EMPTY",
        "MEMORY_BUDGETS_EMPTY",
    }


def test_invalid_fixed_overhead_rejects_batch_config(tmp_path: Path) -> None:
    document = {
        "chunk_sizes": [64],
        "memory_budgets_bytes": [1024],
        "segment_width": 100,
        "fixed_overhead_bytes": -1,
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    config, errors = load_config(path)
    assert config is None
    assert errors[0].code == "FIXED_OVERHEAD_INVALID"


def test_huge_integer_count_is_rejected_without_overflow_exception(tmp_path: Path) -> None:
    document = {
        "samples": [
            {
                "sample_id": "huge",
                "length": 1,
                "counts": [10**400],
                "valid_mask": [True],
            }
        ]
    }
    path = tmp_path / "samples.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    samples, errors, _ = load_samples(path)
    assert samples == []
    assert errors[0].code == "COUNT_NOT_FINITE"
    assert errors[0].field == "counts[0]"


def test_missing_sample_file_is_structured(tmp_path: Path) -> None:
    samples, errors, _ = load_samples(tmp_path / "missing.json")
    assert samples == []
    assert errors[0].code == "SAMPLE_FILE_NOT_FOUND"


def test_cli_returns_two_when_batch_fails(tmp_path: Path) -> None:
    from pollen_batch.cli import main

    exit_code = main(
        [
            "--samples",
            str(tmp_path / "missing.json"),
            "--config",
            str(tmp_path / "missing.json"),
            "--output-dir",
            str(tmp_path / "out"),
            "--quiet",
        ]
    )
    assert exit_code == 2
    assert (tmp_path / "out" / "report.json").exists()
