from __future__ import annotations

from pathlib import Path

from gsb.generator import generate_project
from gsb.loader import load_project


def test_fixed_seed_generation_is_deterministic(tmp_path: Path) -> None:
    first = generate_project(tmp_path / "first", seed=20261129, force=True)
    second = generate_project(tmp_path / "second", seed=20261129, force=True)
    assert (first / "checksums.json").read_bytes() == (second / "checksums.json").read_bytes()
    assert (first / "measurements.jsonl").read_bytes() == (
        second / "measurements.jsonl"
    ).read_bytes()


def test_loader_reports_structural_errors_individually(project_dir: Path) -> None:
    dataset = load_project(project_dir)
    codes = [item.error_code for item in dataset.structural_errors]
    assert len(dataset.terminals) == 8
    assert len(dataset.topology.links) == 26
    assert len(dataset.events) == 7
    assert sum(len(items) for items in dataset.prepared_by_terminal.values()) == 1166
    assert codes.count("duplicate_terminal_rx") == 2
    assert codes.count("unknown_access_point") == 1
    assert codes.count("terminal_clock_regression") == 1
    for error in dataset.structural_errors:
        assert error.input_line > 0
        assert error.detail


def test_measurements_are_sorted_by_terminal_clock(project_dir: Path) -> None:
    dataset = load_project(project_dir)
    for values in dataset.prepared_by_terminal.values():
        clocks = [item.raw.t1_terminal_tx_us for item in values]
        assert clocks == sorted(clocks)
        assert [item.sequence_no for item in values] == list(
            range(1, len(values) + 1)
        )
        for item in values:
            expected_rtt = (
                item.raw.t4_terminal_rx_us
                - item.raw.t1_terminal_tx_us
                - item.raw.t3_platform_tx_us
                + item.raw.t2_platform_rx_us
            )
            assert item.rtt_us == float(expected_rtt)
