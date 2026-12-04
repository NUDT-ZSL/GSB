from __future__ import annotations

from pathlib import Path

import pytest

from coral_station.config import Config
from coral_station.generate import generate_project
from coral_station.pipeline import run_pipeline


@pytest.fixture(scope="session")
def cfg() -> Config:
    return Config()


@pytest.fixture()
def project(tmp_path: Path, cfg: Config) -> Path:
    root = tmp_path / "transect"
    generate_project(root, cfg)
    run_pipeline(root, cfg, full_rebuild=True)
    return root
