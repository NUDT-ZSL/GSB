from __future__ import annotations

from pathlib import Path

from patrol_hint.generator import generate_fixture


def _all_bytes(path: Path) -> dict[str, bytes]:
    return {
        file.name: file.read_bytes()
        for file in sorted(path.iterdir())
        if file.is_file()
    }


def test_same_seed_is_byte_identical(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_fixture(42, first)
    generate_fixture(42, second)
    assert _all_bytes(first) == _all_bytes(second)
    assert set(_all_bytes(first)) == {
        "channels.json",
        "explored.json",
        "grid.json",
        "hint_budget.json",
        "level.json",
        "manifest.json",
        "obstacles.json",
        "patrol.json",
        "player_sequence.json",
        "targets.json",
        "truth.json",
    }


def test_different_seed_changes_output(tmp_path):
    first = tmp_path / "seed_1"
    second = tmp_path / "seed_2"
    generate_fixture(1, first)
    generate_fixture(2, second)
    assert (first / "level.json").read_bytes() != (second / "level.json").read_bytes()
