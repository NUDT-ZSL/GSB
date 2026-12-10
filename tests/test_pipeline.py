from __future__ import annotations

import csv
import json
from pathlib import Path

import torch

from cosmic_ray.audit import audit_runs, build_accounting, inspect_segment
from cosmic_ray.data import prepare_dataset
from cosmic_ray.engine import TrainConfig, run_distributed, run_reference


def _write_fixture(path: Path) -> None:
    rows = [
        ("S-05", 10, 100.0, "1111", 0),
        ("S-01", 4, 50.0, "1111", 0),
        ("S-01", 4, 50.0, "1111", 1),
        ("S-03", 1, 40.0, "0000", 0),
        ("S-04", 1, 60.0, "1010", 0),
        ("S-02", 8, 80.0, "1111", 0),
        ("S-02", 9, 80.0, "1111", 1),
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ("segment_id", "event_count", "exposure_seconds", "mask", "duplicate_flag")
        )
        writer.writerows(rows)


def test_canonicalization_windows_and_tail(tmp_path: Path) -> None:
    source = tmp_path / "records.csv"
    _write_fixture(source)
    data = prepare_dataset(source, accum_window=2)
    assert len(data.records) == 5
    assert data.total_input_rows == 7
    assert data.total_duplicate_rows_suppressed == 2
    assert data.total_invalid_segments == 1
    assert len(data.windows) == 3
    assert [window.segment_count for window in data.windows] == [2, 2, 1]
    assert data.windows[-1].is_tail
    assert data.windows[0].duplicate_returns_suppressed == 2
    assert data.windows[1].invalid_exposure_removed == 1
    assert data.windows[-1].weighted_event_sum == 10.0

    config = TrainConfig(accum_window=2, mode="reference")
    ledger = build_accounting(data, config)
    assert ledger["windows"][0]["weighted_event_sum"] == 13.0
    assert ledger["windows"][-1]["weighted_event_sum"] == 10.0
    assert ledger["totals"]["weighted_event_sum"] == 23.5
    assert ledger["invariants"]["silently_dropped_valid_segments"] == 0
    assert ledger["invariants"]["all_canonical_segments_have_a_window"] is True


def test_segment_ledger_explains_invalid_and_duplicate(tmp_path: Path) -> None:
    source = tmp_path / "records.csv"
    _write_fixture(source)
    data = prepare_dataset(source, accum_window=2)
    reference = run_reference(
        data,
        TrainConfig(accum_window=2, micro_batch=1, epochs=2, hidden=8, mode="reference"),
        tmp_path / "reference",
    )
    invalid = inspect_segment(reference.output_dir / "segment_ledger.csv", "S-03")
    assert invalid["status"] == "invalid"
    assert "whole_invalid_exposure" in invalid["reason_codes"]
    assert invalid["counted_in_training"] == "0"
    assert invalid["needs_retest"] == "1"

    duplicate = inspect_segment(reference.output_dir / "segment_ledger.csv", "S-01")
    assert duplicate["duplicate_rows_suppressed"] == "1"
    assert duplicate["weighted_once"] == "1"
    assert duplicate["window_id"] == "0"


def test_reference_and_two_process_training_align(tmp_path: Path) -> None:
    source = tmp_path / "records.csv"
    _write_fixture(source)
    data = prepare_dataset(source, accum_window=2)
    reference = run_reference(
        data,
        TrainConfig(accum_window=2, micro_batch=1, epochs=4, hidden=8, mode="reference"),
        tmp_path / "reference",
    )
    candidate = run_distributed(
        data,
        TrainConfig(
            accum_window=2,
            micro_batch=1,
            world_size=2,
            epochs=4,
            hidden=8,
            mode="distributed",
        ),
        tmp_path / "candidate",
    )
    audit = audit_runs(reference.output_dir, candidate.output_dir)
    assert audit["aligned"] is True
    assert audit["window_accounting"]["differing_window_count"] == 0
    assert audit["checkpoint"]["max_relative_difference"] <= 1e-5
    assert audit["checkpoint"]["first_parameter_exceeding"] is None
    assert audit["totals"]["all_totals_equal"] is True


def test_reference_checkpoint_is_window_and_microbatch_invariant(
    tmp_path: Path,
) -> None:
    source = tmp_path / "records.csv"
    _write_fixture(source)
    data_a = prepare_dataset(source, accum_window=2)
    data_b = prepare_dataset(source, accum_window=3)
    first = run_reference(
        data_a,
        TrainConfig(accum_window=2, micro_batch=1, epochs=3, hidden=8, mode="reference"),
        tmp_path / "first",
    )
    second = run_reference(
        data_b,
        TrainConfig(accum_window=3, micro_batch=2, epochs=3, hidden=8, mode="reference"),
        tmp_path / "second",
    )
    first_state = torch.load(
        first.checkpoint_path, map_location="cpu", weights_only=False
    )["model_state_dict"]
    second_state = torch.load(
        second.checkpoint_path, map_location="cpu", weights_only=False
    )["model_state_dict"]
    for name in first_state:
        reference = first_state[name].double().reshape(-1)
        candidate = second_state[name].double().reshape(-1)
        relative = (reference - candidate).abs() / torch.clamp(
            torch.maximum(reference.abs(), candidate.abs()), min=1e-15
        )
        assert float(relative.max()) <= 1e-5


def test_failed_checkpoint_locates_window_and_shard(tmp_path: Path) -> None:
    source = tmp_path / "records.csv"
    _write_fixture(source)
    data = prepare_dataset(source, accum_window=2)
    reference = run_reference(
        data,
        TrainConfig(accum_window=2, micro_batch=1, epochs=3, hidden=8, mode="reference"),
        tmp_path / "reference",
    )
    candidate = run_distributed(
        data,
        TrainConfig(
            accum_window=2,
            micro_batch=1,
            world_size=2,
            epochs=3,
            hidden=8,
            mode="distributed",
        ),
        tmp_path / "candidate",
    )
    checkpoint_path = candidate.output_dir / "checkpoint.pt"
    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
    first_name = next(iter(checkpoint["model_state_dict"]))
    tensor = checkpoint["model_state_dict"][first_name]
    tensor.reshape(-1)[0] *= 1.01
    torch.save(checkpoint, checkpoint_path)

    audit = audit_runs(reference.output_dir, candidate.output_dir)
    assert audit["aligned"] is False
    location = audit["checkpoint"]["first_parameter_exceeding"]
    assert location is not None
    assert location["name"] == first_name
    assert location["window_id"] is not None
    assert location["shard_id"] is not None
    assert audit["attribution"] == "training_chain"
    saved = json.loads(
        (candidate.output_dir / "audit" / "alignment.json").read_text(
            encoding="utf-8"
        )
    )
    assert saved["checkpoint"]["first_parameter_exceeding"]["window_id"] is not None
