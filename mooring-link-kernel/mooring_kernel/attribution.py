"""Aggregate degraded windows and attribute bottleneck direction."""

from __future__ import annotations
from collections import Counter
from typing import Any

from .metrics import aggregate_direction_samples


ATTRIBUTION_LABELS = {
    "uplink_bottleneck": "上行瓶颈",
    "downlink_bottleneck": "下行瓶颈",
    "bidirectional_common_cause": "双向共因",
    "undetermined": "证据不足/待定",
}

DIRECTION_FROM_ATTRIBUTION = {
    "uplink_bottleneck": "uplink",
    "downlink_bottleneck": "downlink",
    "bidirectional_common_cause": "both",
    "undetermined": "unknown",
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _direction_evidence(
    direction: str,
    windows: list[dict[str, Any]],
    cycles_by_index: dict[int, dict[str, Any]],
    start_cycle: int,
    end_cycle: int,
    rules: dict[str, Any],
) -> dict[str, Any]:
    samples = []
    for cycle_index in range(start_cycle, end_cycle + 1):
        cycle = cycles_by_index.get(cycle_index)
        if cycle and cycle.get("included_in_window_stats") and cycle.get(direction):
            samples.append(cycle[direction])
    pooled_metrics = aggregate_direction_samples(samples)

    evidence_points: list[tuple[dict[str, Any], float]] = []
    for window in windows:
        for partition in window["partitions"]:
            evaluation = partition.get(f"{direction}_evaluation")
            if evaluation:
                direction_metrics = partition.get("metrics", {}).get(direction) or {}
                weight = float(
                    direction_metrics.get("sample_count")
                    or (int(partition["end_cycle_index"]) - int(partition["start_cycle_index"]) + 1)
                )
                evidence_points.append((evaluation, weight))

    partition_count = len(evidence_points)
    grade_counts = Counter(evaluation["grade"] for evaluation, _ in evidence_points)
    total_weight = sum(weight for _, weight in evidence_points) or 1.0
    abnormal_ratio = (
        sum(weight for evaluation, weight in evidence_points if evaluation["grade"] != "normal")
        / total_weight
        if partition_count
        else 0.0
    )
    severity_mean = (
        sum(int(evaluation["severity_rank"]) * weight for evaluation, weight in evidence_points)
        / total_weight
        if partition_count
        else 0.0
    )
    pressure_values: list[float] = []
    pressure_weighted_sum = 0.0
    for evaluation, weight in evidence_points:
        pressures = []
        for item in evaluation["metric_evaluations"]:
            normal_max = float(item["effective_normal_max"])
            degraded_max = float(item["effective_degraded_max"])
            denominator = max(degraded_max - normal_max, 1e-9)
            pressure = _clamp(
                (float(item["value"]) - normal_max) / denominator,
                0.0,
                2.0,
            )
            pressures.append(pressure)
        partition_pressure = max(pressures) if pressures else 0.0
        pressure_weighted_sum += partition_pressure * weight
    mean_pressure = pressure_weighted_sum / total_weight if evidence_points else 0.0
    pressure_score = _clamp(mean_pressure, 0.0, 1.0)

    weights = rules["weights"]
    score = 100.0 * (
        float(weights["abnormal_ratio"]) * abnormal_ratio
        + float(weights["severity"]) * (severity_mean / 2.0)
        + float(weights["pressure"]) * pressure_score
    )

    return {
        "direction": direction,
        "pooled_metrics": pooled_metrics,
        "partition_evaluation_count": partition_count,
        "grade_counts": dict(sorted(grade_counts.items())),
        "abnormal_partition_ratio": round(abnormal_ratio, 4),
        "weighted_evidence_cycle_units": round(total_weight, 1),
        "mean_severity_rank": round(severity_mean, 3),
        "mean_threshold_pressure": round(mean_pressure, 4),
        "bottleneck_score": round(score, 1),
        "score_components": {
            "abnormal_ratio_component": round(abnormal_ratio, 4),
            "severity_component": round(severity_mean / 2.0, 4),
            "pressure_component": round(pressure_score, 4),
            "weights": weights,
        },
    }


def _decide_attribution(
    uplink_evidence: dict[str, Any],
    downlink_evidence: dict[str, Any],
    window_count: int,
    partition_count: int,
    rules: dict[str, Any],
) -> tuple[str, str, list[str]]:
    score_u = float(uplink_evidence["bottleneck_score"])
    score_d = float(downlink_evidence["bottleneck_score"])
    margin = abs(score_u - score_d)
    basis = [
        f"上行瓶颈评分={score_u:.1f}，下行瓶颈评分={score_d:.1f}，评分差={margin:.1f}",
        (
            "评分由异常分段占比、严重等级和相对阈值压力加权得到；"
            f"权重={rules['weights']}"
        ),
    ]

    if window_count < int(rules["minimum_window_count"]) or partition_count < int(
        rules["minimum_partition_count"]
    ):
        basis.append(
            f"证据覆盖不足：窗口数={window_count}，分段数={partition_count}，"
            f"要求窗口≥{rules['minimum_window_count']}、分段≥{rules['minimum_partition_count']}"
        )
        return "undetermined", "low", basis

    common_min = float(rules["common_direction_min_score"])
    single_min = float(rules["single_direction_min_score"])
    score_margin = float(rules["score_margin"])

    if score_u >= common_min and score_d >= common_min and margin <= score_margin:
        basis.append(
            f"双向评分均≥{common_min:.0f} 且差值≤{score_margin:.0f}，判为双向共因"
        )
        confidence = (
            "high"
            if min(score_u, score_d) >= float(rules.get("confidence_common_min_score", rules["confidence_high_score"]))
            else "medium"
        )
        return "bidirectional_common_cause", confidence, basis

    if score_u >= single_min and score_u - score_d >= score_margin:
        if score_d >= common_min:
            basis.append("下行也存在异常证据，但上行评分显著占优，归为上行瓶颈并保留次要方向证据")
        else:
            basis.append(
                f"上行评分≥{single_min:.0f} 且领先下行≥{score_margin:.0f}，判为上行瓶颈"
            )
        confidence = (
            "high"
            if score_u >= single_min
            and score_u - score_d >= float(rules["confidence_high_margin"])
            else "medium"
        )
        return "uplink_bottleneck", confidence, basis

    if score_d >= single_min and score_d - score_u >= score_margin:
        if score_u >= common_min:
            basis.append("上行也存在异常证据，但下行评分显著占优，归为下行瓶颈并保留次要方向证据")
        else:
            basis.append(
                f"下行评分≥{single_min:.0f} 且领先上行≥{score_margin:.0f}，判为下行瓶颈"
            )
        confidence = (
            "high"
            if score_d >= single_min
            and score_d - score_u >= float(rules["confidence_high_margin"])
            else "medium"
        )
        return "downlink_bottleneck", confidence, basis

    if score_u >= common_min and score_d >= common_min:
        basis.append("双向均有实质异常但评分差距超过单一方向裁定余量，保守判为双向共因")
        return "bidirectional_common_cause", "medium", basis

    basis.append(
        f"没有方向同时满足单一方向阈值 {single_min:.0f} 与领先余量 {score_margin:.0f}，"
        "证据不足以强行归因，标为待定"
    )
    return "undetermined", "low", basis


def aggregate_degradation_intervals(
    windows: list[dict[str, Any]],
    alignment: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    rules = config["attribution_rules"]
    cycles_by_link: dict[str, dict[int, dict[str, Any]]] = {}
    for cycle in alignment["cycles"]:
        cycles_by_link.setdefault(cycle["link_id"], {})[int(cycle["cycle_index"])] = cycle

    intervals: list[dict[str, Any]] = []
    for link_id in sorted({window["link_id"] for window in windows}):
        link_windows = [window for window in windows if window["link_id"] == link_id]
        run: list[dict[str, Any]] = []

        def flush(run_windows: list[dict[str, Any]]) -> None:
            if not run_windows:
                return
            first = run_windows[0]
            last = run_windows[-1]
            start_cycle = int(first["start_cycle_index"])
            end_cycle = int(last["end_cycle_index"])
            link_code = link_id.split("-")[-1]
            interval_id = (
                f"DI-{link_code}-W{int(first['window_index']):03d}-W{int(last['window_index']):03d}"
            )
            cycles_by_index = cycles_by_link.get(link_id, {})
            uplink_evidence = _direction_evidence(
                "uplink", run_windows, cycles_by_index, start_cycle, end_cycle, rules
            )
            downlink_evidence = _direction_evidence(
                "downlink", run_windows, cycles_by_index, start_cycle, end_cycle, rules
            )
            partition_count = sum(len(window["partitions"]) for window in run_windows)
            attribution_type, confidence, basis = _decide_attribution(
                uplink_evidence,
                downlink_evidence,
                len(run_windows),
                partition_count,
                rules,
            )

            segment_map: dict[str, dict[str, Any]] = {}
            cross_segment_windows = 0
            cross_config_windows = 0
            for window in run_windows:
                cross_segment_windows += int(window["cross_segment_window"])
                cross_config_windows += int(window["cross_config_change"])
                for partition in window["partitions"]:
                    segment = partition.get("segment")
                    if segment:
                        segment_map[segment["segment_id"]] = segment

            worst_grade = "normal"
            for window in run_windows:
                if window["severity_rank"] > {"normal": 0, "degraded": 1, "interrupted": 2}[worst_grade]:
                    worst_grade = window["grade"]

            intervals.append(
                {
                    "interval_id": interval_id,
                    "link_id": link_id,
                    "attribution_type": attribution_type,
                    "attribution_label": ATTRIBUTION_LABELS[attribution_type],
                    "degradation_direction": DIRECTION_FROM_ATTRIBUTION[attribution_type],
                    "confidence": confidence,
                    "start_window_id": first["window_id"],
                    "end_window_id": last["window_id"],
                    "window_ids": [window["window_id"] for window in run_windows],
                    "window_indices": [int(window["window_index"]) for window in run_windows],
                    "window_count": len(run_windows),
                    "start_cycle_index": start_cycle,
                    "end_cycle_index": end_cycle,
                    "start_cycle_id": f"C{start_cycle:04d}",
                    "end_cycle_id": f"C{end_cycle:04d}",
                    "start_logical_time": first["start_logical_time"],
                    "end_logical_time": last["end_logical_time"],
                    "duration_cycles": end_cycle - start_cycle + 1,
                    "duration_minutes": round(
                        (end_cycle - start_cycle + 1) * int(config["generator"]["cycle_period_seconds"]) / 60.0,
                        2,
                    ),
                    "worst_grade": worst_grade,
                    "cross_segment_window_count": cross_segment_windows,
                    "cross_config_window_count": cross_config_windows,
                    "evidence": {
                        "uplink": uplink_evidence,
                        "downlink": downlink_evidence,
                        "direction_scores": {
                            "uplink": uplink_evidence["bottleneck_score"],
                            "downlink": downlink_evidence["bottleneck_score"],
                            "margin": round(
                                abs(
                                    uplink_evidence["bottleneck_score"]
                                    - downlink_evidence["bottleneck_score"]
                                ),
                                1,
                            ),
                        },
                        "segments": sorted(segment_map.values(), key=lambda item: item["segment_id"]),
                    },
                    "attribution_basis": basis,
                    "attribution_rule_snapshot": rules,
                }
            )

        for window in link_windows:
            is_degraded = window["grade"] in ("degraded", "interrupted")
            if is_degraded:
                if run and int(window["window_index"]) != int(run[-1]["window_index"]) + 1:
                    flush(run)
                    run = []
                run.append(window)
            elif run:
                flush(run)
                run = []
        flush(run)

    intervals.sort(key=lambda item: (item["link_id"], item["start_cycle_index"]))
    return intervals
