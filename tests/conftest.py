from __future__ import annotations

from pathlib import Path

import pytest

from isolation_replay.config import ExperimentConfig, load_config
from isolation_replay.engine import RunResult, run_experiment


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def config() -> ExperimentConfig:
    return load_config(ROOT / "config" / "experiment.json")


@pytest.fixture(scope="session")
def replay_result(config: ExperimentConfig) -> RunResult:
    return run_experiment(config.config_path, persist=False)
