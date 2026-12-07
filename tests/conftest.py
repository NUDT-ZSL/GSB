"""共享测试夹具：固定种子数据与临时数据库。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from recsys.data_gen import FIXED_SEED, write_dataset  # noqa: E402


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("data")
    return write_dataset(data_dir, seed=FIXED_SEED)


@pytest.fixture(scope="session")
def config(dataset):
    return dataset.config


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "coverage.db"
