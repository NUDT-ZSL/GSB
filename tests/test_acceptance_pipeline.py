from __future__ import annotations

import pytest

from acoustic_survey.pipeline import load_config
from acoustic_survey.utils import REPO_ROOT
from acoustic_survey.verify import run_acceptance


pytestmark = pytest.mark.skipif(
    not (REPO_ROOT / "data" / "truth" / "ground_truth.json").exists(),
    reason="generated canonical dataset is required for end-to-end acceptance",
)


def test_canonical_dataset_passes_all_acceptance_checks() -> None:
    config = load_config(REPO_ROOT / "config" / "survey_config.json")
    acceptance = run_acceptance(
        config,
        REPO_ROOT / "data",
        REPO_ROOT / "outputs",
        REPO_ROOT / "work" / "pytest_acceptance",
        rewrite_report=False,
    )
    failed = [check["check_id"] for check in acceptance["checks"] if not check["passed"]]
    assert acceptance["passed"], f"acceptance failed: {failed}"
    assert acceptance["passed_count"] == acceptance["check_count"] == 9
