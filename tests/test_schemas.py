from __future__ import annotations

import pytest

from sft_conflict.errors import (
    InvalidDifficultyError,
    MissingDifficultyError,
    MissingFieldError,
    UnknownTaskError,
)
from sft_conflict.schemas import DIFFICULTIES, build_strata
from sft_conflict.synthdata import ALL_TASKS, TASKS, generate_dataset


def test_generated_dataset_has_complete_difficulty_layers():
    records = generate_dataset(seed=1, per_difficulty=5)
    strata, summary = build_strata(records, expected_tasks=ALL_TASKS)
    assert set(strata) == set(ALL_TASKS)
    for task in ALL_TASKS:
        assert stratum_complete(strata[task].difficulty_counts)
        assert strata[task].count == 15
    assert summary.accepted == len(records)


def stratum_complete(counts: dict[str, int]) -> bool:
    return all(counts[level] > 0 for level in DIFFICULTIES)


def test_missing_field_raises_business_error():
    record = {
        "sample_id": "x1",
        "task": TASKS[0],
        "instruction": "i",
        "output": "o",
        "difficulty": "易",
    }
    with pytest.raises(MissingFieldError) as exc:
        build_strata([record], expected_tasks=ALL_TASKS, strict=True)
    assert exc.value.error_code == "E_MISSING_FIELD"


def test_illegal_difficulty_raises_business_error():
    record = {
        "sample_id": "x2",
        "task": TASKS[0],
        "instruction": "i",
        "input": "n",
        "output": "o",
        "difficulty": "困难",
    }
    with pytest.raises(InvalidDifficultyError) as exc:
        build_strata([record], strict=True)
    assert exc.value.error_code == "E_INVALID_DIFFICULTY"


def test_missing_difficulty_is_rejected_and_never_trained():
    record = {
        "sample_id": "x3",
        "task": TASKS[0],
        "instruction": "i",
        "input": "n",
        "output": "o",
    }
    with pytest.raises(MissingDifficultyError):
        build_strata([record], strict=True)
    strata, summary = build_strata([record], strict=False)
    assert summary.accepted == 0
    assert all(not stratum.samples for stratum in strata.values())


def test_unknown_task_raises_in_strict_mode():
    record = {
        "sample_id": "x4",
        "task": "not_a_real_task",
        "instruction": "i",
        "input": "n",
        "output": "o",
        "difficulty": "易",
    }
    with pytest.raises(UnknownTaskError):
        build_strata([record], expected_tasks=ALL_TASKS, strict=True)
