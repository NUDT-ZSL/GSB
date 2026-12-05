"""Window metric aggregation and threshold grading primitives."""

from __future__ import annotations
from statistics import fmean
from typing import Any


GRADE_RANK = {"normal": 0, "degraded": 1, "interrupted": 2}
RANK_GRADE = {rank: grade for grade, rank in GRADE_RANK.items()}
METRIC_KEYS = ("latency_ms", "loss_rate", "jitter_ms")


def worse_grade(left: str, right: str) -> str:
    return RANK_GRADE[max(GRADE_RANK[left], GRADE_RANK[right])]


def aggregate_direction_samples(samples: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not samples:
        return None
    latency_values = [float(sample["latency_ms"]) for sample in samples]
    jitter_values = [float(sample["jitter_ms"]) for sample in samples]
    packet_counts = [int(sample.get("packet_count") or 0) for sample in samples]
    lost_packets = [int(sample.get("lost_packets") or 0) for sample in samples]
    total_packets = sum(packet_counts)
    total_lost = sum(lost_packets)
    if total_packets > 0:
        loss_rate = total_lost / total_packets
        loss_basis = "weighted_packets"
    else:
        loss_rate = fmean(float(sample["loss_rate"]) for sample in samples)
        loss_basis = "mean_record_loss_rate"
    return {
        "sample_count": len(samples),
        "mean_latency_ms": round(fmean(latency_values), 3),
        "max_latency_ms": round(max(latency_values), 3),
        "mean_jitter_ms": round(fmean(jitter_values), 3),
        "max_jitter_ms": round(max(jitter_values), 3),
        "loss_rate": round(loss_rate, 4),
        "total_packets": total_packets,
        "total_lost_packets": total_lost,
        "loss_basis": loss_basis,
    }


def evaluate_direction_metrics(
    metrics: dict[str, Any],
    thresholds: dict[str, dict[str, float]],
    threshold_scale: float = 1.0,
) -> dict[str, Any]:
    """Evaluate one direction against normal/degraded upper limits.

    A value above ``degraded_max`` is interrupted; otherwise a value above
    ``normal_max`` is degraded; all values within normal limits are normal.
    """
    evaluations: list[dict[str, Any]] = []
    grade = "normal"
    for metric in METRIC_KEYS:
        if metric in metrics:
            value = float(metrics[metric])
        else:
            value = float(metrics[f"mean_{metric}"])
        base_pair = thresholds[metric]
        normal_max = float(base_pair["normal_max"]) * float(threshold_scale)
        degraded_max = float(base_pair["degraded_max"]) * float(threshold_scale)
        if value > degraded_max:
            metric_grade = "interrupted"
            exceeded_level = "degraded_max"
        elif value > normal_max:
            metric_grade = "degraded"
            exceeded_level = "normal_max"
        else:
            metric_grade = "normal"
            exceeded_level = None
        grade = worse_grade(grade, metric_grade)
        evaluations.append(
            {
                "metric": metric,
                "value": round(value, 4),
                "metric_grade": metric_grade,
                "exceeded_level": exceeded_level,
                "configured_normal_max": float(base_pair["normal_max"]),
                "configured_degraded_max": float(base_pair["degraded_max"]),
                "effective_normal_max": round(normal_max, 6),
                "effective_degraded_max": round(degraded_max, 6),
            }
        )
    return {
        "grade": grade,
        "severity_rank": GRADE_RANK[grade],
        "threshold_scale": float(threshold_scale),
        "thresholds": thresholds,
        "effective_thresholds": {
            metric: {
                "normal_max": round(float(pair["normal_max"]) * float(threshold_scale), 6),
                "degraded_max": round(float(pair["degraded_max"]) * float(threshold_scale), 6),
            }
            for metric, pair in thresholds.items()
        },
        "metric_evaluations": evaluations,
        "breached_metrics": [
            item["metric"] for item in evaluations if item["metric_grade"] != "normal"
        ],
    }


def direction_label(uplink_grade: str, downlink_grade: str) -> str:
    uplink_bad = uplink_grade != "normal"
    downlink_bad = downlink_grade != "normal"
    if uplink_bad and downlink_bad:
        return "both"
    if uplink_bad:
        return "uplink"
    if downlink_bad:
        return "downlink"
    return "none"
