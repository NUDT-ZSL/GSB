from __future__ import annotations

import json
from pathlib import Path

from gate_wheel.generator import generate_files
from gate_wheel.loader import load_bundle

from .conftest import read_json


def test_generated_files_are_byte_reproducible(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first_paths = generate_files(first, 20261203)
    second_paths = generate_files(second, 20261203)

    for key in ("spec", "events", "manifest"):
        assert first_paths[key].read_bytes() == second_paths[key].read_bytes()

    manifest = read_json(first / "manifest.json")
    for filename, metadata in manifest["files"].items():
        import hashlib

        digest = hashlib.sha256((first / filename).read_bytes()).hexdigest()
        assert digest == metadata["sha256"]


def test_seed_changes_measurements_but_not_schema(tmp_path: Path) -> None:
    one = generate_files(tmp_path / "one", 1)["events"].read_bytes()
    two = generate_files(tmp_path / "two", 2)["events"].read_bytes()
    assert one != two
    assert json.loads(one)["events"][0]["event_type"] == "OVERLIMIT"


def test_generated_bundle_validates(sample_workspace: Path) -> None:
    config, events = load_bundle(
        sample_workspace / "wheel_spec.json",
        sample_workspace / "event_stream.json",
    )
    assert config.slots == 8
    assert config.tick_minutes == 5
    assert len(events) == 10
    assert sum(event.is_alarm for event in events) == 8
    assert sum(event.is_cancel for event in events) == 2
    assert [event.logical_minute for event in events] == sorted(
        event.logical_minute for event in events
    )

