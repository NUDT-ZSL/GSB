"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from legal_verify.engine import run_verification
from legal_verify.loader import load_samples
from legal_verify.truth import evaluate_truth

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = REPO_ROOT / "samples"


@pytest.fixture(scope="session")
def sample():
    return load_samples(SAMPLES_DIR)


@pytest.fixture(scope="session")
def result(sample):
    return run_verification(sample)


@pytest.fixture(scope="session")
def truth(sample, result):
    return evaluate_truth(sample, result)


@pytest.fixture()
def verdict_by_id(result):
    return {item["citation_id"]: item for item in result["citation_verdicts"]}
