from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .adjustments import (
    AdjustmentSpec,
    apply_adjustments,
    default_adjustment_specs,
    validate_local_recompute,
)
from .analysis import run_analyses
from .compositor import composite_premultiplied
from .generator import generate_chapter
from .model import ChapterProject
from .snapshot import SnapshotWriteResult, write_snapshot
from .validation import validate_pipeline, verify_determinism


@dataclass
class PipelineRun:
    baseline_project: ChapterProject
    adjusted_project: ChapterProject | None
    snapshots: list[SnapshotWriteResult] = field(default_factory=list)
    baseline_validation: dict[str, Any] = field(default_factory=dict)
    adjusted_validation: dict[str, Any] | None = None
    local_recompute: dict[str, Any] | None = None
    adjustment_records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        baseline_ok = bool(self.baseline_validation.get("passed"))
        adjusted_ok = (
            True
            if self.adjusted_validation is None
            else bool(self.adjusted_validation.get("passed"))
        )
        return baseline_ok and adjusted_ok


def create_project(
    seed: int, chapter: int, width: int, height: int
) -> ChapterProject:
    return generate_chapter(
        seed=seed,
        chapter=chapter,
        width=width,
        height=height,
    )


def execute_run(
    out_dir: Path,
    seed: int = 20261130,
    chapter: int = 3,
    width: int = 640,
    height: int = 360,
    adjustment_specs: list[AdjustmentSpec] | None = None,
    apply_default_adjustment: bool = True,
) -> PipelineRun:
    baseline = create_project(seed, chapter, width, height)
    deterministic = verify_determinism(baseline)
    baseline_result = composite_premultiplied(baseline, capture_ledger=True)
    baseline_analyses = run_analyses(baseline, baseline_result)
    baseline_validation = validate_pipeline(
        baseline,
        baseline_result,
        baseline_analyses,
        deterministic,
    )
    baseline_snapshot = write_snapshot(
        out_dir=out_dir,
        project=baseline,
        result=baseline_result,
        analyses=baseline_analyses,
        validation=baseline_validation,
        adjustments=[],
    )
    run = PipelineRun(
        baseline_project=baseline,
        adjusted_project=None,
        snapshots=[baseline_snapshot],
        baseline_validation=baseline_validation,
    )
    if baseline_snapshot.created:
        run.snapshots[-1] = baseline_snapshot

    specs = adjustment_specs
    if specs is None and apply_default_adjustment:
        specs = default_adjustment_specs(baseline)
    if not specs:
        return run

    change = apply_adjustments(baseline, specs)
    if not change.records:
        return run
    adjusted_result = composite_premultiplied(change.project, capture_ledger=True)
    local_report, local_arrays = validate_local_recompute(
        baseline, change, adjusted_result
    )
    adjusted_analyses = run_analyses(change.project, adjusted_result)
    adjusted_validation = validate_pipeline(
        change.project,
        adjusted_result,
        adjusted_analyses,
        deterministic,
        local_recompute=local_report,
    )
    adjusted_snapshot = write_snapshot(
        out_dir=out_dir,
        project=change.project,
        result=adjusted_result,
        analyses=adjusted_analyses,
        validation=adjusted_validation,
        adjustments=change.records,
        local_recompute=local_report,
        local_arrays=local_arrays,
    )
    run.adjusted_project = change.project
    run.snapshots.append(adjusted_snapshot)
    run.adjusted_validation = adjusted_validation
    run.local_recompute = local_report
    run.adjustment_records = change.records
    return run


def summarize_run(run: PipelineRun, out_dir: Path) -> dict[str, Any]:
    out_dir = Path(out_dir).resolve()
    latest = run.snapshots[-1]
    return {
        "passed": run.passed,
        "seed": run.baseline_project.seed,
        "chapter": run.baseline_project.chapter_id,
        "branch_name": run.baseline_project.branch_name,
        "out_dir": str(out_dir),
        "snapshots": [item.public_dict(out_dir) for item in run.snapshots],
        "latest": latest.public_dict(out_dir),
        "baseline_checks": {
            "passed": run.baseline_validation.get("passed"),
            "check_count": run.baseline_validation.get("check_count"),
            "failed_check_count": run.baseline_validation.get(
                "failed_check_count"
            ),
        },
        "adjusted_checks": (
            None
            if run.adjusted_validation is None
            else {
                "passed": run.adjusted_validation.get("passed"),
                "check_count": run.adjusted_validation.get("check_count"),
                "failed_check_count": run.adjusted_validation.get(
                    "failed_check_count"
                ),
            }
        ),
        "adjustment_records": run.adjustment_records,
        "local_recompute": (
            None
            if run.local_recompute is None
            else {
                "consistent": run.local_recompute.get("consistent"),
                "first_divergence": run.local_recompute.get("first_divergence"),
                "affected_pixel_count": run.local_recompute.get(
                    "affected_pixel_count"
                ),
                "recomputed_roi": run.local_recompute.get("recomputed_roi"),
            }
        ),
    }

