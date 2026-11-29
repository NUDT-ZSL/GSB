"""Independent comparison of analysis output against generator truth."""

from __future__ import annotations

from typing import Any

import numpy as np


DEFAULT_TOLERANCES = {
    "clock_offset_s": 0.030,
    "clock_rate_ratio": 0.00025,
    "phase_boundary_s": 0.110,
    "phase_frame_index": 1,
    "gap_boundary_s": 0.170,
    "segment_boundary_s": 0.080,
}


def _difference(
    differences: list[dict[str, Any]],
    check: str,
    location: dict[str, Any],
    value: Any,
    truth: Any,
    error: float | int | None,
    tolerance: float | int,
    passed: bool,
    message: str,
) -> None:
    if passed:
        return
    differences.append(
        {
            "check": check,
            "location": location,
            "estimated": value,
            "truth": truth,
            "error": error,
            "tolerance": tolerance,
            "message": message,
        }
    )


def _truth_gaps(truth: dict[str, Any], camera_id: str) -> list[dict[str, Any]]:
    camera = truth.get("camera_coverage", {}).get(camera_id, {})
    window = truth.get("analysis_window_s", {})
    start = float(window.get("start_s", 0.0))
    end = float(window.get("end_s", 0.0))
    result: list[dict[str, Any]] = []
    record_start = float(camera.get("record_start_s", start))
    record_end = float(camera.get("record_end_s", end))
    if record_start > start:
        result.append({"kind": "start_delay", "start_s": start, "end_s": record_start})
    for item in camera.get("dropped_frame_intervals_s", []):
        result.append(
            {
                "kind": "dropped_frames",
                "start_s": float(item["start_s"]),
                "end_s": float(item["end_s"]),
            }
        )
    if record_end < end:
        result.append({"kind": "end_shortfall", "start_s": record_end, "end_s": end})
    return result


def compare_with_truth(
    result: dict[str, Any],
    truth: dict[str, Any],
    tolerances: dict[str, float] | None = None,
) -> dict[str, Any]:
    tolerance = {**DEFAULT_TOLERANCES, **(tolerances or {})}
    differences: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    clock_reports = {
        item["camera_id"]: item
        for item in result.get("clock_sync", {}).get("cameras", [])
    }
    for camera_id, true_clock in truth.get("clock", {}).items():
        report = clock_reports.get(camera_id)
        if report is None:
            differences.append(
                {
                    "check": "clock_missing",
                    "location": {"camera_id": camera_id},
                    "message": "真值中的机位没有可用时钟拟合结果",
                }
            )
            continue
        intercept_error = abs(
            float(report.get("intercept_s", 0.0))
            - float(true_clock.get("intercept_s", 0.0))
        )
        rate_error = abs(
            float(report.get("rate_ratio", 0.0))
            - float(true_clock.get("rate_ratio", 0.0))
        )
        offset_ok = intercept_error <= tolerance["clock_offset_s"]
        rate_ok = rate_error <= tolerance["clock_rate_ratio"]
        checks.append(
            {
                "check": "clock_fit",
                "camera_id": camera_id,
                "intercept_error_s": round(intercept_error, 9),
                "rate_ratio_error": round(rate_error, 9),
                "passed": offset_ok and rate_ok,
            }
        )
        _difference(
            differences,
            "clock_intercept",
            {"camera_id": camera_id},
            report.get("intercept_s"),
            true_clock.get("intercept_s"),
            intercept_error,
            tolerance["clock_offset_s"],
            offset_ok,
            "时钟偏移估计超出容差",
        )
        _difference(
            differences,
            "clock_rate_ratio",
            {"camera_id": camera_id},
            report.get("rate_ratio"),
            true_clock.get("rate_ratio"),
            rate_error,
            tolerance["clock_rate_ratio"],
            rate_ok,
            "时钟速率比估计超出容差",
        )
        residual = report.get("residual_rms_s")
        if residual is not None and float(residual) > max(0.045, tolerance["clock_offset_s"]):
            differences.append(
                {
                    "check": "clock_residual",
                    "location": {"camera_id": camera_id},
                    "estimated": residual,
                    "tolerance": max(0.045, tolerance["clock_offset_s"]),
                    "message": "拟合残差 RMS 超出容差",
                }
            )

    true_phases = {item["id"]: item for item in truth.get("phases", [])}
    estimated_phases = {
        item["id"]: item for item in result.get("phase_timeline", {}).get("phases", [])
    }
    for phase_id, true_phase in true_phases.items():
        phase = estimated_phases.get(phase_id)
        if phase is None:
            differences.append(
                {
                    "check": "phase_missing",
                    "location": {"phase_id": phase_id},
                    "message": "分析结果缺少该阶段",
                }
            )
            continue
        start_error = abs(float(phase["start_s"]) - float(true_phase["true_start_s"]))
        start_ok = start_error <= tolerance["phase_boundary_s"]
        _difference(
            differences,
            "phase_start_time",
            {"phase_id": phase_id},
            phase["start_s"],
            true_phase["true_start_s"],
            start_error,
            tolerance["phase_boundary_s"],
            start_ok,
            "阶段起始时间超出容差",
        )
        end_error = abs(float(phase["end_s"]) - float(true_phase["true_end_s"]))
        end_ok = end_error <= tolerance["phase_boundary_s"]
        _difference(
            differences,
            "phase_end_time",
            {"phase_id": phase_id},
            phase["end_s"],
            true_phase["true_end_s"],
            end_error,
            tolerance["phase_boundary_s"],
            end_ok,
            "阶段结束时间超出容差",
        )
        boundary = phase.get("start_boundary_frame") or phase.get("boundary_frame") or {}
        camera_id = boundary.get("camera_id")
        true_frame = true_phase.get("boundary_frames", {}).get(camera_id)
        if true_frame is not None and boundary.get("frame_index") is not None:
            frame_error = abs(
                int(boundary["frame_index"]) - int(true_frame["frame_index"])
            )
            frame_ok = frame_error <= tolerance["phase_frame_index"]
            checks.append(
                {
                    "check": "phase_boundary_frame",
                    "phase_id": phase_id,
                    "camera_id": camera_id,
                    "frame_error": frame_error,
                    "passed": frame_ok,
                }
            )
            _difference(
                differences,
                "phase_boundary_frame",
                {"phase_id": phase_id, "camera_id": camera_id},
                boundary.get("frame_index"),
                true_frame["frame_index"],
                frame_error,
                tolerance["phase_frame_index"],
                frame_ok,
                "阶段边界帧索引超出容差",
            )
        elif true_frame is not None:
            differences.append(
                {
                    "check": "phase_boundary_frame_missing",
                    "location": {"phase_id": phase_id, "camera_id": camera_id},
                    "message": "阶段边界帧缺失",
                }
            )
        end_boundary = phase.get("end_boundary_frame") or {}
        end_camera = end_boundary.get("camera_id")
        true_end_frame = true_phase.get("end_frames", {}).get(end_camera)
        if true_end_frame is not None and end_boundary.get("frame_index") is not None:
            end_frame_error = abs(
                int(end_boundary["frame_index"]) - int(true_end_frame["frame_index"])
            )
            end_frame_ok = end_frame_error <= tolerance["phase_frame_index"]
            checks.append(
                {
                    "check": "phase_end_boundary_frame",
                    "phase_id": phase_id,
                    "camera_id": end_camera,
                    "frame_error": end_frame_error,
                    "passed": end_frame_ok,
                }
            )
            _difference(
                differences,
                "phase_end_boundary_frame",
                {"phase_id": phase_id, "camera_id": end_camera},
                end_boundary.get("frame_index"),
                true_end_frame["frame_index"],
                end_frame_error,
                tolerance["phase_frame_index"],
                end_frame_ok,
                "阶段结束边界帧索引超出容差",
            )
        elif true_end_frame is not None:
            differences.append(
                {
                    "check": "phase_end_boundary_frame_missing",
                    "location": {"phase_id": phase_id, "camera_id": end_camera},
                    "message": "阶段结束边界帧缺失",
                }
            )
        checks.append(
            {
                "check": "phase_interval",
                "phase_id": phase_id,
                "start_error_s": round(start_error, 6),
                "end_error_s": round(end_error, 6),
                "passed": start_ok and end_ok,
            }
        )

    completeness = {
        item["camera_id"]: item
        for item in result.get("completeness", {}).get("cameras", [])
    }
    for camera_id in truth.get("camera_coverage", {}):
        report = completeness.get(camera_id)
        if report is None:
            differences.append(
                {
                    "check": "completeness_missing",
                    "location": {"camera_id": camera_id},
                    "message": "完整度报告缺少该机位",
                }
            )
            continue
        estimated_gaps = list(report.get("gaps", []))
        true_gaps = _truth_gaps(truth, camera_id)
        used_estimated: set[int] = set()
        for true_gap in true_gaps:
            candidates: list[tuple[float, int]] = []
            for index, gap in enumerate(estimated_gaps):
                if index in used_estimated:
                    continue
                if (
                    true_gap["kind"] == "dropped_frames"
                    and gap.get("kind") not in {"dropped_frames", "frame_drop"}
                ):
                    continue
                if true_gap["kind"] != "dropped_frames" and gap.get("kind") != true_gap["kind"]:
                    continue
                start_error = abs(float(gap["start_s"]) - true_gap["start_s"])
                end_error = abs(float(gap["end_s"]) - true_gap["end_s"])
                candidates.append((start_error + end_error, index))
            if not candidates:
                differences.append(
                    {
                        "check": "coverage_gap_missing",
                        "location": {"camera_id": camera_id, "kind": true_gap["kind"]},
                        "truth": true_gap,
                        "message": "完整度报告未定位到真值缺口",
                    }
                )
                continue
            _, chosen = min(candidates)
            used_estimated.add(chosen)
            gap = estimated_gaps[chosen]
            start_error = abs(float(gap["start_s"]) - true_gap["start_s"])
            end_error = abs(float(gap["end_s"]) - true_gap["end_s"])
            gap_ok = (
                start_error <= tolerance["gap_boundary_s"]
                and end_error <= tolerance["gap_boundary_s"]
            )
            checks.append(
                {
                    "check": "coverage_gap",
                    "camera_id": camera_id,
                    "kind": true_gap["kind"],
                    "start_error_s": round(start_error, 6),
                    "end_error_s": round(end_error, 6),
                    "passed": gap_ok,
                }
            )
            _difference(
                differences,
                "coverage_gap_boundary",
                {"camera_id": camera_id, "kind": true_gap["kind"]},
                {
                    "start_s": gap["start_s"],
                    "end_s": gap["end_s"],
                },
                {
                    "start_s": true_gap["start_s"],
                    "end_s": true_gap["end_s"],
                },
                max(start_error, end_error),
                tolerance["gap_boundary_s"],
                gap_ok,
                "覆盖缺口边界定位超出容差",
            )

    composite = result.get("composite", {})
    segments = composite.get("segments", [])
    previous_end = None
    for segment in segments:
        segment_id = segment.get("id")
        start = float(segment["start_s"])
        end = float(segment["end_s"])
        if end <= start:
            differences.append(
                {
                    "check": "segment_non_positive",
                    "location": {"segment_id": segment_id},
                    "message": "合成分段时长非正",
                }
            )
        if previous_end is not None and start < previous_end - 1e-7:
            differences.append(
                {
                    "check": "segment_overlap",
                    "location": {"segment_id": segment_id},
                    "estimated": {"start_s": start, "previous_end_s": previous_end},
                    "message": "合成分段与上一段重叠或界点倒退",
                }
            )
        if previous_end is not None and start > previous_end + tolerance["segment_boundary_s"]:
            differences.append(
                {
                    "check": "segment_gap",
                    "location": {"segment_id": segment_id},
                    "estimated": {"start_s": start, "previous_end_s": previous_end},
                    "message": "相邻合成分段之间存在未声明的空隙",
                }
            )
        previous_end = end
        if segment.get("uncovered"):
            continue
        camera_id = segment.get("source_camera")
        local_interval = segment.get("source_local_interval_s") or {}
        report = clock_reports.get(camera_id)
        if report is None:
            differences.append(
                {
                    "check": "segment_camera_unknown",
                    "location": {"segment_id": segment_id, "camera_id": camera_id},
                    "message": "合成分段来源机位没有时钟拟合结果",
                }
            )
            continue
        rate = float(report["rate_ratio"])
        intercept = float(report["intercept_s"])
        mapped_start = intercept + rate * float(local_interval.get("start_s", 0.0))
        mapped_end = intercept + rate * float(local_interval.get("end_s", 0.0))
        start_error = abs(mapped_start - start)
        end_error = abs(mapped_end - end)
        interval_ok = (
            start_error <= tolerance["segment_boundary_s"]
            and end_error <= tolerance["segment_boundary_s"]
        )
        checks.append(
            {
                "check": "segment_local_mapping",
                "segment_id": segment_id,
                "camera_id": camera_id,
                "start_error_s": round(start_error, 6),
                "end_error_s": round(end_error, 6),
                "passed": interval_ok,
            }
        )
        _difference(
            differences,
            "segment_local_mapping",
            {"segment_id": segment_id, "camera_id": camera_id},
            {"common_start_s": mapped_start, "common_end_s": mapped_end},
            {"common_start_s": start, "common_end_s": end},
            max(start_error, end_error),
            tolerance["segment_boundary_s"],
            interval_ok,
            "机位内取用区间反算共同时间后与合成分段边界不一致",
        )
        frame_start = segment.get("source_frame_start_index")
        frame_end = segment.get("source_frame_end_index_exclusive")
        if frame_start is not None and frame_end is not None and frame_end <= frame_start:
            differences.append(
                {
                    "check": "segment_frame_range",
                    "location": {"segment_id": segment_id, "camera_id": camera_id},
                    "estimated": [frame_start, frame_end],
                    "message": "来源帧区间为空",
                }
            )
        truth_camera = truth.get("camera_coverage", {}).get(camera_id, {})
        coverage_intervals = truth_camera.get("coverage_intervals_s", [])
        if coverage_intervals:
            covered_fraction = 0.0
            for truth_interval in coverage_intervals:
                covered_fraction += max(
                    0.0,
                    min(end, float(truth_interval["end_s"]))
                    - max(start, float(truth_interval["start_s"])),
                )
            if covered_fraction + tolerance["segment_boundary_s"] < end - start:
                differences.append(
                    {
                        "check": "segment_outside_camera_coverage",
                        "location": {"segment_id": segment_id, "camera_id": camera_id},
                        "estimated": {
                            "segment_start_s": start,
                            "segment_end_s": end,
                            "truth_covered_s": round(covered_fraction, 6),
                        },
                        "message": "合成分段取用区间超出真值机位有效覆盖",
                    }
                )
        for drop in truth_camera.get("dropped_frame_intervals_s", []):
            overlap = min(end, float(drop["end_s"])) - max(start, float(drop["start_s"]))
            if overlap > tolerance["segment_boundary_s"]:
                differences.append(
                    {
                        "check": "segment_uses_dropped_frames",
                        "location": {"segment_id": segment_id, "camera_id": camera_id},
                        "estimated": {"start_s": start, "end_s": end},
                        "truth_gap": drop,
                        "message": "合成分段静默使用了真值丢帧区间",
                    }
                )

    for phase in estimated_phases.values():
        phase_id = phase["id"]
        overlaps = [
            segment
            for segment in segments
            if min(float(segment["end_s"]), float(phase["end_s"]))
            > max(float(segment["start_s"]), float(phase["start_s"]))
        ]
        if not overlaps:
            differences.append(
                {
                    "check": "phase_not_in_composite",
                    "location": {"phase_id": phase_id},
                    "message": "阶段没有对应合成分段",
                }
            )
        elif not any(not segment.get("uncovered") for segment in overlaps):
            differences.append(
                {
                    "check": "phase_only_uncovered",
                    "location": {"phase_id": phase_id},
                    "message": "阶段在合成时间线中只有无源区间",
                }
            )

    total_checks = len(checks) + len(differences)
    return {
        "available": True,
        "passed": not differences,
        "tolerances": tolerance,
        "summary": {
            "difference_count": len(differences),
            "check_count": total_checks,
            "clock_cameras_checked": len(truth.get("clock", {})),
            "phases_checked": len(true_phases),
            "gaps_checked": sum(
                len(_truth_gaps(truth, camera_id))
                for camera_id in truth.get("camera_coverage", {})
            ),
            "segments_checked": len(segments),
        },
        "checks": checks,
        "differences": differences,
    }


def compare_snapshots(
    full_result: dict[str, Any],
    incremental_result: dict[str, Any],
) -> dict[str, Any]:
    """Compare the stable analytical portions of two result snapshots."""

    def strip_runtime_flags(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: strip_runtime_flags(item)
                for key, item in value.items()
                if key not in {"reused"}
            }
        if isinstance(value, list):
            return [strip_runtime_flags(item) for item in value]
        return value

    ignored = {"recompute", "created_at", "run_manifest"}
    keys = ("clock_sync", "composite", "phase_timeline", "cue_alignment", "completeness")
    differences: list[str] = []
    for key in keys:
        left = full_result.get(key)
        right = incremental_result.get(key)
        left = strip_runtime_flags(left)
        right = strip_runtime_flags(right)
        if left != right:
            differences.append(key)
    return {
        "passed": not differences,
        "differing_sections": differences,
        "ignored_metadata": sorted(ignored),
    }

