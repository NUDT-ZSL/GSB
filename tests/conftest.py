import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from shadow_puppet import samples


@pytest.fixture(scope="session")
def sample():
    return samples.build_sample(seed=20260705)


@pytest.fixture()
def temp_workdir(tmp_path):
    workdir = tmp_path / "wb"
    workdir.mkdir()
    yield str(workdir)
    shutil.rmtree(str(workdir), ignore_errors=True)
