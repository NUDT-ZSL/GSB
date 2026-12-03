"""对齐后时间线、踩点偏差分布、编舞容差与真值核对。"""

from __future__ import annotations

import numpy as np

from .config import AlignConfig
from .objective import ObjectiveEval
from .optimizer import OptimizeResult
from .sample import Sample, embedded_truth_table


def aligned_timeline(
    sample: Sample, result: OptimizeResult
) -> list[dict]:
    """输出重排后的关键帧时间线（逐关节记录，帧时间共享）。"""
    eval_now: ObjectiveEval = result.final_eval  # type: ignore[assignment]
    frames = sample.frames
    frame_lookup: dict[tuple[int, int], int] = {
        (int(row[0]), int(row[1])): idx
        for idx, row in enumerate(frames)
    }
    timeline: list[dict] = []
    for kf in sample.keyframes:
        idx = frame_lookup[(kf["segment_id"], kf["frame_idx"])]
        beat_idx = int(eval_now.selected_beat_index[idx])
        timeline.append(
            {
                "segment_id": kf["segment_id"],
                "frame_idx": kf["frame_idx"],
                "joint_id": kf["joint_id"],
                "joint_xyz": kf["joint_xyz"],
                "observed_time": kf["observed_time"],
                "aligned_time": float(eval_now.aligned_times[idx]),
                "nearest_beat_index": beat_idx,
                "nearest_beat_time": float(
                    eval_now.selected_beat_times[idx]
                ),
                "nearest_beat_intensity": float(
                    sample.beat_intensities[beat_idx]
                ),
                "deviation_seconds": float(eval_now.residuals[idx]),
            }
        )
    return timeline


def segment_reports(
    sample: Sample, result: OptimizeResult, config: AlignConfig
) -> list[dict]:
    eval_now: ObjectiveEval = result.final_eval  # type: ignore[assignment]
    reports: list[dict] = []
    for sid, spec in enumerate(sample.segments):
        mask = eval_now.frame_segments == sid
        deviations = eval_now.residuals[mask]
        abs_dev = np.abs(deviations)
        over = abs_dev > config.choreography_tol
        reports.append(
            {
                "segment_id": sid,
                "shift": float(result.shift[sid]),
                "scale": float(result.scale[sid]),
                "segment_loss": float(eval_now.per_segment_loss[sid]),
                "weighted_sq_sum": float(
                    eval_now.per_segment_sqsum[sid]
                ),
                "frame_count": int(mask.sum()),
                "max_abs_deviation": float(abs_dev.max()),
                "mean_abs_deviation": float(abs_dev.mean()),
                "rmse_deviation": float(
                    np.sqrt(np.mean(deviations**2))
                ),
                "deviation_quantiles": {
                    "p50": float(np.quantile(abs_dev, 0.5)),
                    "p90": float(np.quantile(abs_dev, 0.9)),
                    "p99": float(np.quantile(abs_dev, 0.99)),
                },
                "over_tolerance_frame_count": int(over.sum()),
                "needs_manual_tuning": bool(over.any()),
            }
        )
    return reports


def tolerance_report(
    sample: Sample, result: OptimizeResult, config: AlignConfig
) -> dict:
    reports = segment_reports(sample, result, config)
    flagged = [
        {
            "segment_id": item["segment_id"],
            "over_tolerance_frame_count": item[
                "over_tolerance_frame_count"
            ],
            "max_abs_deviation": item["max_abs_deviation"],
        }
        for item in reports
        if item["needs_manual_tuning"]
    ]
    all_pass = not flagged
    return {
        "choreography_tol_seconds": config.choreography_tol,
        "all_segments_within_tolerance": all_pass,
        # 容差未达标时整体结果不得标记为已对齐
        "alignment_status": "aligned" if all_pass else "needs_manual_tuning",
        "flagged_segments": flagged,
        "segment_reports": reports,
    }


def truth_comparison(
    sample: Sample, result: OptimizeResult
) -> dict:
    truth = embedded_truth_table(sample)
    rows: list[dict] = []
    shift_errors = []
    scale_errors = []
    for item in truth:
        sid = item["segment_id"]
        shift_err = float(result.shift[sid] - item["true_shift"])
        scale_err = float(result.scale[sid] - item["true_scale"])
        shift_errors.append(abs(shift_err))
        scale_errors.append(abs(scale_err))
        rows.append(
            {
                "segment_id": sid,
                "embedded_shift": item["embedded_shift"],
                "embedded_scale": item["embedded_scale"],
                "expected_true_shift": item["true_shift"],
                "expected_true_scale": item["true_scale"],
                "solved_shift": float(result.shift[sid]),
                "solved_scale": float(result.scale[sid]),
                "shift_abs_error": abs(shift_err),
                "scale_abs_error": abs(scale_err),
            }
        )
    return {
        "segments": rows,
        "max_shift_abs_error": float(max(shift_errors)),
        "max_scale_abs_error": float(max(scale_errors)),
    }
