from __future__ import annotations

from pathlib import Path

from gsb.verification import run_verification


def test_resume_and_incremental_event_are_bitwise_equivalent(project_dir: Path) -> None:
    result = run_verification(project_dir, split_sequence=40)
    assert result["passed"] is True
    assert result["deterministic_generation"]["passed"] is True
    assert result["resume_bitwise_equal"]["passed"] is True
    assert result["incremental_event_equivalence"]["passed"] is True
    assert result["incremental_event_equivalence"]["recomputed_terminals"] == ["T06"]
