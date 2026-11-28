"""Business-facing report builders backed by persisted frame records."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import default_paths, validate_frame_range
from .db import Repository
from .errors import PipelineError, from_value_error


def _repository(root: Path | str | None) -> Repository:
    return Repository(default_paths(Path(root) if root else None)["database"])


def _frames(
    repository: Repository,
    run_id: str,
    start_frame: int | None,
    end_frame: int | None,
) -> tuple[dict[str, Any], list[dict[str, Any]], int, int]:
    run = repository.get_run(run_id)
    if run is None:
        raise PipelineError("RUN_NOT_FOUND", f"run {run_id} does not exist", 404)
    count = int(run["frame_count"])
    start = 0 if start_frame is None else int(start_frame)
    end = count - 1 if end_frame is None else int(end_frame)
    try:
        start, end = validate_frame_range(start, end, count)
    except ValueError as exc:
        raise from_value_error(exc) from exc
    frames = repository.list_frames(run_id, start=start, end=end)
    return run, frames, start, end


def quality_report(
    run_id: str,
    root: Path | str | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
) -> dict[str, Any]:
    repository = _repository(root)
    run, frames, start, end = _frames(repository, run_id, start_frame, end_frame)
    complete = [frame for frame in frames if frame["status"] == "complete"]
    failed: list[dict[str, Any]] = []
    per_frame: list[dict[str, Any]] = []
    for frame in complete:
        quality = frame["quality"] or {}
        item = {
            "frame_index": frame["frame_index"],
            "reused": frame["reused"],
            "passed": bool(quality.get("passed")),
            "deliverable": bool(quality.get("deliverable")),
            "line_straightness_px": quality.get("line_straightness_px"),
            "ideal_line_straightness_px": quality.get(
                "ideal_line_straightness_px"
            ),
            "line_tolerance_px": quality.get("line_tolerance_px"),
            "label_sharpness": quality.get("label_sharpness"),
            "ideal_label_sharpness": quality.get("ideal_label_sharpness"),
            "label_sharpness_ratio": quality.get("label_sharpness_ratio"),
            "sharpness_tolerance_ratio": quality.get(
                "sharpness_tolerance_ratio"
            ),
            "motion_estimation_error_px": quality.get(
                "motion_estimation_error_px"
            ),
            "resampling_interpolation_error_px": quality.get(
                "resampling_interpolation_error_px"
            ),
            "failures": quality.get("failures", []),
            "failure_sources": quality.get("failure_sources", []),
            "critical_visible": quality.get("critical_visible"),
            "critical_min_coverage_ratio": quality.get(
                "critical_min_coverage_ratio"
            ),
        }
        per_frame.append(item)
        if not item["deliverable"]:
            failed.append(
                {
                    "frame_index": item["frame_index"],
                    "failures": item["failures"],
                    "failure_sources": item["failure_sources"],
                    "quality_passed": item["passed"],
                    "critical_visible": item["critical_visible"],
                }
            )
    return {
        "run_id": run_id,
        "status": run["status"],
        "start_frame": start,
        "end_frame": end,
        "frames_in_range": len(frames),
        "complete_frames": len(complete),
        "passed_frames": sum(1 for item in per_frame if item["passed"]),
        "deliverable_frames": sum(1 for item in per_frame if item["deliverable"]),
        "failed_frames": failed,
        "all_deliverable": bool(complete and not failed),
        "frames": per_frame,
    }


def crop_report(
    run_id: str,
    root: Path | str | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
) -> dict[str, Any]:
    repository = _repository(root)
    run, frames, start, end = _frames(repository, run_id, start_frame, end_frame)
    report_frames = []
    for frame in frames:
        if frame["status"] != "complete":
            continue
        delivery = frame["delivery"] or {}
        report_frames.append(
            {
                "frame_index": frame["frame_index"],
                "reused": frame["reused"],
                "strategy": delivery.get("strategy"),
                "source_size": delivery.get("source_size"),
                "target_resolution": delivery.get("target_resolution"),
                "black_border_ratio": delivery.get("black_border_ratio"),
                "black_border_pixels": delivery.get("black_border_pixels"),
                "valid_rect": delivery.get("valid_rect"),
                "crop_rect": delivery.get("crop_rect"),
                "fill_warning": delivery.get("fill_warning"),
                "critical_regions": delivery.get("critical_regions"),
                "critical_visible": delivery.get("critical_visible"),
                "deliverable": bool(
                    (frame["quality"] or {}).get("deliverable")
                ),
            }
        )
    risk_frames = [
        item["frame_index"] for item in report_frames if not item["deliverable"]
    ]
    return {
        "run_id": run_id,
        "status": run["status"],
        "start_frame": start,
        "end_frame": end,
        "strategy_counts": {
            strategy: sum(
                1 for item in report_frames if item["strategy"] == strategy
            )
            for strategy in sorted(
                {item["strategy"] for item in report_frames if item["strategy"]}
            )
        },
        "risk_frames": risk_frames,
        "frames": report_frames,
    }


def reuse_report(
    run_id: str,
    root: Path | str | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
) -> dict[str, Any]:
    repository = _repository(root)
    _, frames, start, end = _frames(
        repository, run_id, start_frame, end_frame
    )
    items = [
        {
            "frame_index": frame["frame_index"],
            "reused": bool(frame["reused"]),
            "source_run_id": frame["source_run_id"],
            "source_frame_index": frame["source_frame_index"],
            "status": frame["status"],
        }
        for frame in frames
    ]
    intervals: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for item in items:
        if item["reused"]:
            if current is None:
                current = {
                    "start_frame": item["frame_index"],
                    "end_frame": item["frame_index"],
                    "source_run_id": item["source_run_id"],
                    "frames": 1,
                }
            else:
                current["end_frame"] = item["frame_index"]
                current["frames"] += 1
        elif current is not None:
            intervals.append(current)
            current = None
    if current is not None:
        intervals.append(current)
    return {
        "run_id": run_id,
        "start_frame": start,
        "end_frame": end,
        "reused_frame_count": sum(1 for item in items if item["reused"]),
        "recomputed_frame_count": sum(1 for item in items if not item["reused"]),
        "reuse_intervals": intervals,
        "frames": items,
    }


def motion_report(
    run_id: str,
    root: Path | str | None = None,
    start_frame: int | None = None,
    end_frame: int | None = None,
) -> dict[str, Any]:
    repository = _repository(root)
    _, frames, start, end = _frames(repository, run_id, start_frame, end_frame)
    return {
        "run_id": run_id,
        "start_frame": start,
        "end_frame": end,
        "frames": [
            {
                "frame_index": frame["frame_index"],
                "status": frame["status"],
                "motion": frame["motion"],
                "trajectory": frame["trajectory"],
                "row_timing": frame["row_timing"],
                "row_offsets": frame["row_offsets"],
                "correction": frame["correction"],
                "transform": frame["transform"],
                "truth_validation": frame["truth_validation"],
                "reused": frame["reused"],
            }
            for frame in frames
        ],
    }
