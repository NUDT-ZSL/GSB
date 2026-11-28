from __future__ import annotations

from pathlib import Path

import pytest

from gsb.generator import generate_project
from gsb.service import NetworkService


@pytest.fixture(scope="session")
def project_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("project") / "network_project"
    return generate_project(root, seed=20261129, force=True)


@pytest.fixture
def service(project_dir: Path, tmp_path: Path) -> NetworkService:
    instance = NetworkService(project_dir, tmp_path / "service.sqlite3")
    yield instance
    instance.close()
