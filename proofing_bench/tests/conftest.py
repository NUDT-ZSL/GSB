import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from proofing_bench import config as cfg
from proofing_bench.pipeline import run_pipeline


@pytest.fixture(scope="session")
def report():
    return run_pipeline()


@pytest.fixture(scope="session")
def batches():
    from proofing_bench.generator import generate_dataset

    generated, _ = generate_dataset()
    return generated


@pytest.fixture(scope="session")
def stage_names():
    return cfg.STAGES
