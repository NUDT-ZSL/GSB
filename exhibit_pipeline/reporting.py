from __future__ import annotations

from collections import Counter
from fractions import Fraction
from typing import Any

from .audio import StageAudioResult
from .bitrate import TerminalAllocation
from .config import Project
from .geometry import GeometryPlan
from .timeline import StagePlan, Timeline


def crosswalk_rows(timeline: Timeline) -> list[dict[str, Any]]:
    tb = timeline.project.timebase
    rows = []
    for stage in timeline.stages:
        fps = stage.clip.effective_fps or Fraction(0, 1)
        rows.append(
            {
                "stage_id": stage.stage_id,
                "title": stage.stage["title"],
                "start_tick": stage.start_tick,
                "end_tick": stage.end_tick,
                "duration_ticks": stage.duration_ticks,
                "start_frame_30": stage.start_frame,
                "end_frame_30": stage.end_frame,
                "start_sample_48k": stage.start_sample,
                "end_sample_48k": stage.end_sample,
                "source_clip": stage.clip.config["id"],
                "source_kind": stage.clip.config["kind"],
                "source_fps": f"{fps.numerator}/{fps.denominator}",
                "source_frame_position": stage.source_frame_position,
                "source_frame_floor": stage.source_frame_floor,
                "source_frame_ceil": stage.source_frame_ceil,
                "source_timestamp_us": stage.source_timestamp_us_effective,
                "timestamp_source": stage.timestamp_source,
                "pixel_aspect_ratio": f"{stage.clip.config['sar'][0]}:{stage.clip.config['sar'][1]}",
                "display_aspect_ratio": round(stage.clip.display_aspect, 9),
                "start_seconds_exact": float(Fraction(stage.start_tick, tb.tick_hz)),
                "end_seconds_exact": float(Fraction(stage.end_tick, tb.tick_hz)),
            }
        )
    return rows


def terminal_crosswalk_rows(timeline: Timeline, audio_results: dict[tuple[str, str], StageAudioResult]) -> list[dict[str, Any]]:
    rows = []
    tb = timeline.project.timebase
    for stage in timeline.stages:
        for terminal_id, terminal in timeline.project.raw["terminals"].items():
            rate = int(terminal["audio_rate"])
            audio = audio_results[(stage.stage_id, terminal_id)]
            rows.append(
                {
                    "stage_id": stage.stage_id,
                    "terminal_id": terminal_id,
                    "tick_hz": tb.tick_hz,
                    "target_fps": f"{tb.target_fps_num}/{tb.target_fps_den}",
                    "start_tick": stage.start_tick,
                    "end_tick": stage.end_tick,
                    "start_frame": stage.start_frame,
                    "end_frame": stage.end_frame,
                    "audio_rate": rate,
                    "start_sample": tb.ticks_to_samples(stage.start_tick, rate),
                    "end_sample": tb.ticks_to_samples(stage.end_tick, rate),
                    "marker_expected_sample": audio.marker_expected_sample,
                    "marker_expected_ms": round(audio.marker_expected_sample * 1000.0 / rate, 6),
                }
            )
    return rows


def timebase_calibration_rows(timeline: Timeline) -> list[dict[str, Any]]:
    """Show the same integer instant rendered at all source frame rates."""
    tick_hz = timeline.project.timebase.tick_hz
    rates = [24, 25, 30, 50]
    rows = []
    for stage in timeline.stages:
        for rate in rates:
            exact = Fraction(stage.start_tick * rate, tick_hz)
            floor_index = exact.numerator // exact.denominator
            ceil_index = (exact.numerator + exact.denominator - 1) // exact.denominator
            exact_us = Fraction(stage.start_tick * 1_000_000, tick_hz)
            floor_us = Fraction(floor_index * 1_000_000, rate)
            ceil_us = Fraction(ceil_index * 1_000_000, rate)
            nearest_error_us = min(abs(exact_us - floor_us), abs(exact_us - ceil_us))
            rows.append(
                {
                    "stage_id": stage.stage_id,
                    "start_tick": stage.start_tick,
                    "start_seconds_exact": float(Fraction(stage.start_tick, tick_hz)),
                    "native_fps": rate,
                    "exact_source_frame_position": f"{exact.numerator}/{exact.denominator}",
                    "source_frame_floor": floor_index,
                    "source_frame_ceil": ceil_index,
                    "floor_frame_time_us": round(float(floor_us), 6),
                    "ceil_frame_time_us": round(float(ceil_us), 6),
                    "nearest_frame_time_error_us": round(float(nearest_error_us), 6),
                    "maps_to_same_instant": nearest_error_us < Fraction(1_000_000, rate),
                }
            )
    return rows


def frame_conversion_rows(timeline: Timeline) -> list[dict[str, Any]]:
    rows = []
    for stage in timeline.stages:
        for row in stage.frame_rows:
            rows.append({**row, "clip_id": stage.clip.config["id"]})
    return rows


def conversion_summary_rows(timeline: Timeline) -> list[dict[str, Any]]:
    rows = []
    for stage in timeline.stages:
        methods = Counter(row["method"] for row in stage.frame_rows)
        rows.append(
            {
                "stage_id": stage.stage_id,
                "clip_id": stage.clip.config["id"],
                "source_kind": stage.clip.config["kind"],
                "source_fps": f"{stage.clip.effective_fps.numerator}/{stage.clip.effective_fps.denominator}",
                "target_fps": "30/1",
                "output_frames": len(stage.frame_rows),
                "interpolated_frames": stage.interpolated_frames,
                "real_frames_used": stage.real_frames_used,
                "unique_source_frames": stage.unique_source_frames,
                "methods": dict(methods),
                "bitrate_statistics_exclude_interpolated": True,
            }
        )
    return rows


def interlace_rows(timeline: Timeline) -> list[dict[str, Any]]:
    rows = []
    for stage in timeline.stages:
        analysis = stage.field_analysis
        if analysis is None:
            rows.append(
                {
                    "stage_id": stage.stage_id,
                    "clip_id": stage.clip.config["id"],
                    "kind": "progressive",
                    "declared_order": "progressive",
                    "detected_order": "progressive",
                    "field_order_matches": True,
                    "scan_jitter_detected": False,
                    "jitter_px": 0.0,
                    "jitter_threshold_px": 0.0,
                    "conversion": stage.frame_rows[0]["method"] if stage.frame_rows else "direct",
                    "evidence": {},
                }
            )
        else:
            rows.append(
                {
                    "stage_id": stage.stage_id,
                    "clip_id": stage.clip.config["id"],
                    "kind": "interlaced",
                    "declared_order": analysis.declared_order,
                    "detected_order": analysis.detected_order,
                    "field_order_matches": analysis.field_order_matches,
                    "scan_jitter_detected": analysis.scan_jitter_detected,
                    "jitter_px": analysis.jitter_px,
                    "jitter_threshold_px": analysis.jitter_threshold_px,
                    "conversion": "bob_deinterlace_to_50p_then_target_retime",
                    "top_first_score": analysis.top_first_score,
                    "bottom_first_score": analysis.bottom_first_score,
                    "score_margin": analysis.score_margin,
                    "evidence": analysis.evidence,
                }
            )
    return rows


def geometry_rows(
    geometry: dict[tuple[str, str], GeometryPlan],
    timeline: Timeline,
) -> list[dict[str, Any]]:
    clip_by_stage = {stage.stage_id: stage.clip.config["id"] for stage in timeline.stages}
    rows = []
    for plan in geometry.values():
        row = plan.report_row()
        row["clip_id"] = clip_by_stage.get(plan.stage_id, "")
        row["segment_path"] = f"packages/{plan.terminal_id}/segments/{plan.stage_id}.mp4"
        rows.append(row)
    return rows


def bitrate_rows(allocations: dict[str, TerminalAllocation], timeline: Timeline) -> list[dict[str, Any]]:
    clip_by_stage = {stage.stage_id: stage.clip.config["id"] for stage in timeline.stages}
    rows = []
    for allocation in allocations.values():
        for item in allocation.stages:
            row = item.report_row()
            row["clip_id"] = clip_by_stage.get(item.stage_id, "")
            row["segment_path"] = f"packages/{item.terminal_id}/segments/{item.stage_id}.mp4"
            rows.append(row)
    return rows


def audio_rows(
    audio_results: dict[tuple[str, str], StageAudioResult],
    timeline: Timeline,
) -> list[dict[str, Any]]:
    clip_by_stage = {stage.stage_id: stage.clip.config["id"] for stage in timeline.stages}
    rows = []
    for result in audio_results.values():
        row = result.report_row()
        row["clip_id"] = clip_by_stage.get(result.stage_id, "")
        row["segment_path"] = f"packages/{result.terminal_id}/segments/{result.stage_id}.mp4"
        rows.append(row)
    return rows


def base_diagnostics(
    timeline: Timeline,
    allocations: dict[str, TerminalAllocation],
    geometry: dict[tuple[str, str], GeometryPlan],
    audio_results: dict[tuple[str, str], StageAudioResult],
) -> list[dict[str, Any]]:
    diagnostics = list(timeline.issues)
    for stage in timeline.stages:
        analysis = stage.field_analysis
        if analysis and not analysis.field_order_matches:
            diagnostics.append(
                _diag(
                    "FIELD_ORDER_LABEL_MISMATCH",
                    "warning",
                    stage.stage_id,
                    stage.clip.config["id"],
                    "",
                    "场序元数据与图像运动连续性判定不一致，已按检测场序反交错",
                    {
                        "declared": analysis.declared_order,
                        "detected": analysis.detected_order,
                        "top_first_score": analysis.top_first_score,
                        "bottom_first_score": analysis.bottom_first_score,
                        "score_margin": analysis.score_margin,
                    },
                    "timeline/interlace_analysis.csv",
                )
            )
        if analysis and analysis.scan_jitter_detected:
            diagnostics.append(
                _diag(
                    "SCAN_JITTER_DETECTED",
                    "warning",
                    stage.stage_id,
                    stage.clip.config["id"],
                    "",
                    "行扫描抖动超过阈值；采用同场垂直插值逐行转换，保留抖动证据",
                    {
                        "jitter_px": analysis.jitter_px,
                        "threshold_px": analysis.jitter_threshold_px,
                        "jitter_fields": analysis.jitter_field_count,
                        "total_fields": analysis.total_fields,
                    },
                    "timeline/interlace_analysis.csv",
                )
            )
        for terminal_id in timeline.project.raw["terminals"]:
            key = (stage.stage_id, terminal_id)
            geom = geometry[key]
            if not geom.within_dar_tolerance or not geom.within_canvas:
                diagnostics.append(
                    _diag(
                        "GEOMETRY_PLAN_OUT_OF_TOLERANCE",
                        "error",
                        stage.stage_id,
                        stage.clip.config["id"],
                        terminal_id,
                        "几何计划的有效宽高比或画布边界超差",
                        {
                            "dar_error": geom.dar_error,
                            "bar_overflow_px": geom.bar_overflow_px,
                            "content_rect": geom.rect,
                        },
                        "timeline/geometry_correction.csv",
                    )
                )
            audio = audio_results[key]
            tolerance = float(timeline.project.raw.get("sync_tolerance_ms", 20.0))
            if abs(audio.source_offset_ms) > tolerance:
                diagnostics.append(
                    _diag(
                        "AV_SYNC_SOURCE_OFFSET_EXCEEDED",
                        "warning",
                        stage.stage_id,
                        stage.clip.config["id"],
                        terminal_id,
                        "源音频标记相对画面标记超差，已进行阶段内校正",
                        {
                            "source_offset_ms": audio.source_offset_ms,
                            "tolerance_ms": tolerance,
                            "classification": audio.offset_classification,
                            "correction_ms": audio.correction_ms,
                            "expected_marker_sample": audio.marker_expected_sample,
                            "detected_marker_sample": audio.pre_correction_marker_sample,
                        },
                        "reports/av_sync.csv",
                    )
                )
    for terminal_id, allocation in allocations.items():
        terminal = timeline.project.terminal(terminal_id)
        if not allocation.feasible:
            diagnostics.append(
                _diag(
                    "TERM_BUDGET_INFEASIBLE",
                    "error",
                    "",
                    "",
                    terminal_id,
                    "总码率预算扣除音频与封装余量后，低于该终端全部阶段的最低视频码率之和",
                    {
                        "budget_kbps": allocation.budget_kbps,
                        "audio_kbps": allocation.audio_kbps,
                        "available_video_kbps": allocation.available_video_kbps,
                        "minimum_required_video_kbps": int(terminal.get("min_video_kbps", 0))
                        * len(allocation.stages),
                        "allocated_video_kbps": allocation.allocated_video_kbps,
                    },
                    f"packages/{terminal_id}/manifest.json",
                )
            )
    return diagnostics


def ground_truth_comparison(
    project: Project,
    timeline: Timeline,
    allocations: dict[str, TerminalAllocation],
    geometry: dict[tuple[str, str], GeometryPlan],
    audio_results: dict[tuple[str, str], StageAudioResult],
) -> dict[str, Any]:
    path_value = project.raw.get("ground_truth_path")
    if not path_value:
        return {"available": False, "reason": "project has no ground_truth_path"}
    truth_path = project.resolve(path_value)
    if not truth_path.exists():
        return {"available": False, "reason": f"missing {truth_path}"}
    import json

    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    truth_stages = {item["stage_id"]: item for item in truth["stages"]}
    comparisons: list[dict[str, Any]] = []
    all_pass = True
    for stage in timeline.stages:
        expected = truth_stages[stage.stage_id]
        detected_order = stage.field_analysis.detected_order if stage.field_analysis else "progressive"
        jitter = bool(stage.field_analysis and stage.field_analysis.scan_jitter_detected)
        timebase_ok = (
            stage.start_tick == expected["start_tick"]
            and stage.end_tick == expected["end_tick"]
            and abs(float(Fraction(stage.start_tick, project.timebase.tick_hz)) - expected["start_s"]) < 1e-9
        )
        order_ok = detected_order == expected["actual_field_order"]
        jitter_ok = jitter == bool(expected["scan_jitter"])
        geometry_ok = all(
            geometry[(stage.stage_id, terminal_id)].within_dar_tolerance
            and geometry[(stage.stage_id, terminal_id)].within_canvas
            for terminal_id in project.raw["terminals"]
        )
        injected_offset = float(expected.get("audio_sync_injection_ms", 0.0))
        measured_offsets = [
            audio_results[(stage.stage_id, terminal_id)].source_offset_ms for terminal_id in project.raw["terminals"]
        ]
        offset_error = max(abs(value - injected_offset) for value in measured_offsets)
        audio_ok = offset_error <= 2.0
        stage_pass = timebase_ok and order_ok and jitter_ok and geometry_ok and audio_ok
        all_pass = all_pass and stage_pass
        comparisons.append(
            {
                "stage_id": stage.stage_id,
                "timebase_expected": {
                    "start_tick": expected["start_tick"],
                    "end_tick": expected["end_tick"],
                },
                "timebase_actual": {"start_tick": stage.start_tick, "end_tick": stage.end_tick},
                "timebase_pass": timebase_ok,
                "field_order_expected": expected["actual_field_order"],
                "field_order_detected": detected_order,
                "field_order_pass": order_ok,
                "scan_jitter_expected": bool(expected["scan_jitter"]),
                "scan_jitter_detected": jitter,
                "scan_jitter_pass": jitter_ok,
                "geometry_pass": geometry_ok,
                "audio_injected_offset_ms": injected_offset,
                "audio_measured_offset_ms": max(measured_offsets, key=lambda value: abs(value - injected_offset)),
                "audio_offset_error_ms": offset_error,
                "audio_offset_pass": audio_ok,
                "stage_pass": stage_pass,
            }
        )
    return {
        "available": True,
        "truth_path": str(truth_path),
        "all_pass": all_pass,
        "stages": comparisons,
        "anomaly_expectations": truth.get("anomalies", {}),
    }


def _diag(
    code: str,
    severity: str,
    stage_id: str,
    clip_id: str,
    terminal_id: str,
    message: str,
    evidence: dict[str, Any],
    table: str,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "stage_id": stage_id,
        "clip_id": clip_id,
        "terminal_id": terminal_id,
        "message": message,
        "evidence": evidence,
        "recompute_locator": {
            "stage_id": stage_id,
            "clip_id": clip_id,
            "terminal_id": terminal_id,
            "table": table,
        },
    }

