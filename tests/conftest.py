from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tunnel_qc.config import load_thresholds
from tunnel_qc.generate_sample import generate_dataset


@pytest.fixture(scope="session")
def data_dir() -> Path:
    path = ROOT / "data"
    if not (path / "panorama.png").exists():
        generate_dataset(path)
    return path


@pytest.fixture()
def dataset_copy(data_dir: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "data"
    shutil.copytree(data_dir, dst)
    return dst


@pytest.fixture(scope="session")
def thresholds_path() -> Path:
    return ROOT / "config" / "thresholds.json"


@pytest.fixture(scope="session")
def cfg(thresholds_path: Path):
    return load_thresholds(thresholds_path)
