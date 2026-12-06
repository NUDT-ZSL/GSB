from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import load_config
from app.validation import load_and_validate, load_event_stream


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def lab_inputs():
    config = load_config(ROOT / "data/config.json")
    replicas, devices, errors = load_and_validate(
        ROOT / "data/replicas.json",
        ROOT / "data/devices.json",
    )
    assert not errors
    events = load_event_stream(ROOT / "data/events.json", replicas)
    return config, replicas, devices, events


@pytest.fixture(scope="session")
def sample_result(lab_inputs):
    from app.state_machine import run_kernel

    config, replicas, devices, events = lab_inputs
    return run_kernel(config, replicas, devices, events)


def read_json(path: Path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)

