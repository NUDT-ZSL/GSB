"""端到端验收评估：低置信帧是否对应真实振翅脉冲。

真值来自生成器写出的 ``*.truth.json`` 中 ``wing_pulse_intervals_s``；
按帧跨度与脉冲区间的重叠秒数（默认 >=20ms）标记真值正帧，再与
批次置信度清单做逐帧混淆统计。同时汇总参考误差的两类原因清单。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .batch import write_json
from .pipeline import BatchRun


def load_truth_metadata(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def pulse_positive_frame_set(
    frame_rows: list[dict[str, Any]],
    intervals_s: list[list[float]],
    overlap_min_s: float = 0.02,
) -> set[int]:
    positive: set[int] = set()
    for row in frame_rows:
        f_start = float(row["start_time_s"])
        f_end = float(row["end_time_s"])
        for interval in intervals_s or []:
            p_start, p_end = float(interval[0]), float(interval[1])
            overlap = min(f_end, p_end) - max(f_start, p_start)
            if overlap >= overlap_min_s:
                positive.add(int(row["frame_index"]))
                break
    return positive


def evaluate_run(run: BatchRun, *, overlap_min_s: float = 0.02) -> dict[str, Any]:
    per_recording: dict[str, Any] = {}
    total_tp = total_fp = total_fn = total_tn = 0
    swarm_metrics: dict[str, Any] = {}

    for rec_run in run.runs:
        plan_rec = run.plan.recordings[rec_run.plan_index]
        truth = load_truth_metadata(plan_rec.truth_metadata_path)
        intervals = truth.get("wing_pulse_intervals_s", [])
        positive = pulse_positive_frame_set(plan_rec.frame_rows(), intervals, overlap_min_s)
        low_conf = set(rec_run.ledger.low_confidence_indices)
        frame_count = rec_run.result.frame_count if hasattr(rec_run.result, "frame_count") else len(rec_run.ledger.rows)

        tp = len(low_conf & positive)
        fp = len(low_conf - positive)
        fn = len(positive - low_conf)
        tn = frame_count - len(low_conf | positive)
        precision = tp / (tp + fp) if (tp + fp) else 1.0
        recall = tp / (tp + fn) if (tp + fn) else 1.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

        ref_summary = rec_run.reference.summary
        per_recording[rec_run.recording_id] = {
            "scene": truth.get("scene"),
            "frame_count": frame_count,
            "truth_pulse_interval_count": len(intervals),
            "truth_pulse_frame_indices": sorted(positive),
            "low_confidence_frame_indices": sorted(low_conf),
            "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "label_counts": rec_run.ledger.label_counts,
            "account_anomaly_frames": rec_run.ledger.account_anomaly_indices,
            "reference": {
                "mean_sd_overall_db": ref_summary.get("mean_sd_overall_db"),
                "error_frame_count": ref_summary.get("error_frame_count"),
                "reference_band_absent_count": ref_summary.get("reference_band_absent_count"),
                "reference_band_absent_frames": ref_summary.get("reference_band_absent_frames"),
                "reference_band_missing_frames": ref_summary.get("reference_band_missing_frames"),
                "recon_strategy_failure_frames": ref_summary.get("recon_strategy_failure_frames"),
                "reference_band_missing_count": ref_summary.get("reference_band_missing_count"),
                "recon_strategy_failure_count": ref_summary.get("recon_strategy_failure_count"),
            },
            "length_consistent": rec_run.result.length_audit["length_consistent"],
        }
        total_tp += tp
        total_fp += fp
        total_fn += fn
        total_tn += tn
        if rec_run.recording_id == "swarm_pulse" or truth.get("scene") == "swarm_pulse":
            swarm_metrics = per_recording[rec_run.recording_id]

    precision_all = total_tp / (total_tp + total_fp) if (total_tp + total_fp) else 1.0
    recall_all = total_tp / (total_tp + total_fn) if (total_tp + total_fn) else 1.0
    f1_all = (
        2 * precision_all * recall_all / (precision_all + recall_all)
        if precision_all + recall_all > 0
        else 0.0
    )

    swarm_precision = float(swarm_metrics.get("precision", 0.0))
    swarm_recall = float(swarm_metrics.get("recall", 0.0))
    batch_absent = sum(
        item.get("reference", {}).get("reference_band_absent_count", 0) for item in per_recording.values()
    )
    batch_missing_cause = sum(
        item.get("reference", {}).get("reference_band_missing_count", 0) for item in per_recording.values()
    )
    batch_failure_cause = sum(
        item.get("reference", {}).get("recon_strategy_failure_count", 0) for item in per_recording.values()
    )
    checks = {
        "swarm_recall_ge_0.70": swarm_recall >= 0.70,
        "swarm_precision_ge_0.75": swarm_precision >= 0.75,
        "all_length_consistent": all(item["length_consistent"] for item in per_recording.values()),
        "stable_hum_has_reference_missing_frames": (
            per_recording.get("stable_hum", {})
            .get("reference", {})
            .get("reference_band_absent_count", 0)
            >= 5
        ),
        "reference_missing_cause_list_nonempty": batch_missing_cause >= 1,
        "recon_failure_cause_list_nonempty": batch_failure_cause >= 10,
        "reference_band_absent_criterion_covers_frames": batch_absent >= 100,
        "three_scenes_present": len(per_recording) >= 3,
    }
    passed = all(checks.values())

    report = {
        "batch_id": run.batch_id,
        "overlap_min_s": overlap_min_s,
        "overall_pulse_detection": {
            "tp": total_tp,
            "fp": total_fp,
            "fn": total_fn,
            "tn": total_tn,
            "precision": precision_all,
            "recall": recall_all,
            "f1": f1_all,
        },
        "swarm_pulse": swarm_metrics,
        "per_recording": per_recording,
        "checks": checks,
        "passed": passed,
    }
    write_json(run.batch_dir / "acceptance_report.json", report)
    return report
