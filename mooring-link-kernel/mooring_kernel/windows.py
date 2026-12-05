"""Sliding-window bidirectional metrics and cross-boundary grading."""

from __future__ import annotations
from typing import Any

from .config import config_change_cycles, threshold_version_at
from .metrics import aggregate_direction_samples, direction_label, evaluate_direction_metrics, worse_grade
from .segments import find_segment
from .timeutils import cycle_logical_time


def _segment_summary(segment: dict[str, Any]) -> dict[str, Any]:
    return {
        "segment_id": segment["segment_id"],
        "segment_key": segment["segment_key"],
        "label": segment["label"],
        "start_cycle_index": segment["start_cycle_index"],
        "end_cycle_index": segment["end_cycle_index"],
        "rope_state": segment["rope_state"],
        "tide_band": segment["tide_band"],
        "threshold_scale": segment["threshold_scale"],
        "risk_weight": segment["risk_weight"],
        "same_link_occurrence_count": segment.get("same_link_occurrence_count"),
        "port_occurrence_count": segment.get("port_occurrence_count"),
        "periodic_pattern_expected": segment.get("periodic_pattern_expected"),
    }


def _split_descriptions(
    link_id: str,
    boundaries: list[int],
    segments: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    changes = set(config_change_cycles(config))
    descriptions: list[dict[str, Any]] = []
    for boundary_cycle in boundaries[1:]:
        kinds: list[str] = []
        description_parts: list[str] = []
        if boundary_cycle in changes:
            old_version = threshold_version_at(config, boundary_cycle - 1)["version"]
            new_version = threshold_version_at(config, boundary_cycle)["version"]
            kinds.append("threshold_config_change")
            description_parts.append(f"阈值配置 {old_version} → {new_version}")
        current_segment = find_segment(segments, boundary_cycle)
        previous_segment = find_segment(segments, boundary_cycle - 1)
        if current_segment is not None and (
            previous_segment is None or current_segment["segment_id"] != previous_segment["segment_id"]
        ):
            kinds.append("operational_segment_boundary")
            description_parts.append(
                f"作业段 {previous_segment['segment_id'] if previous_segment else 'NA'}("
                f"{previous_segment['segment_key'] if previous_segment else 'NA'}) → "
                f"{current_segment['segment_id']}({current_segment['segment_key']})"
            )
        descriptions.append(
            {
                "cycle_index": boundary_cycle,
                "cycle_id": f"C{boundary_cycle:04d}",
                "boundary_kinds": kinds,
                "description": "；".join(description_parts) or "周期分段边界",
            }
        )
    return descriptions


def build_windows(
    cycles_by_link: dict[str, list[dict[str, Any]]],
    segments_by_link: dict[str, list[dict[str, Any]]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    window_config = config["window"]
    window_cycles = int(window_config["window_cycles"])
    step_cycles = int(window_config["step_cycles"])
    min_ratio = float(window_config.get("min_paired_cycle_ratio", 0.5))
    cycle_count = int(config["generator"]["cycle_count"])
    start_time = config["generator"]["start_time"]
    period_seconds = int(config["generator"]["cycle_period_seconds"])
    config_changes = set(config_change_cycles(config))

    all_windows: list[dict[str, Any]] = []

    for link_id in sorted(cycles_by_link):
        cycles = cycles_by_link[link_id]
        cycles_by_index = {int(cycle["cycle_index"]): cycle for cycle in cycles}
        segments = segments_by_link.get(link_id, [])
        link_code = link_id.split("-")[-1]
        starts = list(range(1, cycle_count - window_cycles + 2, step_cycles))

        for window_index, start_cycle in enumerate(starts, start=1):
            end_cycle = start_cycle + window_cycles - 1
            window_id = f"W-{link_code}-{window_index:03d}"
            boundary_starts = {start_cycle}
            for change_cycle in config_changes:
                if start_cycle < change_cycle <= end_cycle:
                    boundary_starts.add(change_cycle)
            for segment in segments:
                segment_start = int(segment["start_cycle_index"])
                if start_cycle < segment_start <= end_cycle:
                    boundary_starts.add(segment_start)
            boundaries = sorted(boundary_starts)
            split_boundaries = _split_descriptions(link_id, boundaries, segments, config)

            partitions: list[dict[str, Any]] = []
            for partition_index, partition_start in enumerate(boundaries, start=1):
                partition_end = (
                    boundaries[partition_index] - 1
                    if partition_index < len(boundaries)
                    else end_cycle
                )
                partition_cycles = [
                    cycles_by_index[index]
                    for index in range(partition_start, partition_end + 1)
                    if index in cycles_by_index
                ]
                eligible_cycles = [
                    cycle for cycle in partition_cycles if cycle.get("included_in_window_stats")
                ]
                uplink_samples = [
                    cycle["uplink"] for cycle in eligible_cycles if cycle.get("uplink")
                ]
                downlink_samples = [
                    cycle["downlink"] for cycle in eligible_cycles if cycle.get("downlink")
                ]
                uplink_metrics = aggregate_direction_samples(uplink_samples)
                downlink_metrics = aggregate_direction_samples(downlink_samples)

                version = threshold_version_at(config, partition_start)
                segment = find_segment(segments, partition_start)
                threshold_scale = float(segment["threshold_scale"]) if segment else 1.0

                uplink_evaluation = (
                    evaluate_direction_metrics(
                        uplink_metrics, version["thresholds"], threshold_scale
                    )
                    if uplink_metrics
                    else None
                )
                downlink_evaluation = (
                    evaluate_direction_metrics(
                        downlink_metrics, version["thresholds"], threshold_scale
                    )
                    if downlink_metrics
                    else None
                )

                grades = [
                    evaluation["grade"]
                    for evaluation in (uplink_evaluation, downlink_evaluation)
                    if evaluation is not None
                ]
                partition_grade = max(grades, key=lambda grade: {"normal": 0, "degraded": 1, "interrupted": 2}[grade]) if grades else "normal"
                uplink_bad = bool(uplink_evaluation and uplink_evaluation["grade"] != "normal")
                downlink_bad = bool(downlink_evaluation and downlink_evaluation["grade"] != "normal")
                partition_direction = direction_label(
                    uplink_evaluation["grade"] if uplink_evaluation else "normal",
                    downlink_evaluation["grade"] if downlink_evaluation else "normal",
                )

                partitions.append(
                    {
                        "partition_id": f"{window_id}-P{partition_index:02d}",
                        "partition_index": partition_index,
                        "start_cycle_index": partition_start,
                        "end_cycle_index": partition_end,
                        "start_cycle_id": f"C{partition_start:04d}",
                        "end_cycle_id": f"C{partition_end:04d}",
                        "start_logical_time": cycle_logical_time(start_time, partition_start, period_seconds),
                        "end_logical_time": cycle_logical_time(start_time, partition_end, period_seconds),
                        "config_version": version["version"],
                        "config_effective_cycle_index": int(version["effective_cycle_index"]),
                        "segment": _segment_summary(segment) if segment else None,
                        "metrics": {
                            "uplink": uplink_metrics,
                            "downlink": downlink_metrics,
                        },
                        "uplink_evaluation": uplink_evaluation,
                        "downlink_evaluation": downlink_evaluation,
                        "grade": partition_grade,
                        "direction": partition_direction,
                        "uplink_degraded": uplink_bad,
                        "downlink_degraded": downlink_bad,
                    }
                )

            window_cycle_records = [
                cycles_by_index[index]
                for index in range(start_cycle, end_cycle + 1)
                if index in cycles_by_index
            ]
            eligible_window_cycles = [
                cycle for cycle in window_cycle_records if cycle.get("included_in_window_stats")
            ]
            overall_uplink = aggregate_direction_samples(
                [cycle["uplink"] for cycle in eligible_window_cycles if cycle.get("uplink")]
            )
            overall_downlink = aggregate_direction_samples(
                [cycle["downlink"] for cycle in eligible_window_cycles if cycle.get("downlink")]
            )
            unpaired_in_window = [
                {
                    "cycle_id": cycle["cycle_id"],
                    "cycle_index": cycle["cycle_index"],
                    "missing_direction": cycle.get("missing_direction"),
                }
                for cycle in window_cycle_records
                if cycle.get("pair_state") != "paired"
            ]
            paired_ratio = (
                len(eligible_window_cycles) / float(len(window_cycle_records))
                if window_cycle_records
                else 0.0
            )

            window_grade = "normal"
            for partition in partitions:
                window_grade = worse_grade(window_grade, partition["grade"])
            uplink_abnormal = any(partition["uplink_degraded"] for partition in partitions)
            downlink_abnormal = any(partition["downlink_degraded"] for partition in partitions)
            window_direction = direction_label(
                "degraded" if uplink_abnormal else "normal",
                "degraded" if downlink_abnormal else "normal",
            )

            distinct_config_versions = {partition["config_version"] for partition in partitions}
            distinct_segment_ids = {
                partition["segment"]["segment_id"]
                for partition in partitions
                if partition.get("segment")
            }
            cross_config = len(distinct_config_versions) > 1
            cross_segment = len(distinct_segment_ids) > 1
            critical_partitions = [
                partition["partition_id"]
                for partition in partitions
                if partition["grade"] == window_grade and window_grade != "normal"
            ]

            window = {
                "window_id": window_id,
                "link_id": link_id,
                "window_index": window_index,
                "window_size_cycles": window_cycles,
                "step_cycles": step_cycles,
                "start_cycle_index": start_cycle,
                "end_cycle_index": end_cycle,
                "start_cycle_id": f"C{start_cycle:04d}",
                "end_cycle_id": f"C{end_cycle:04d}",
                "start_logical_time": cycle_logical_time(start_time, start_cycle, period_seconds),
                "end_logical_time": cycle_logical_time(start_time, end_cycle, period_seconds),
                "boundaries": {
                    "window_start_cycle_index": start_cycle,
                    "window_end_cycle_index": end_cycle,
                    "split_cycle_indices": boundaries[1:],
                    "split_boundaries": split_boundaries,
                },
                "cross_segment_window": cross_segment,
                "cross_config_change": cross_config,
                "cross_boundary_types": sorted(
                    {kind for boundary in split_boundaries for kind in boundary["boundary_kinds"]}
                ),
                "partition_method": "；".join(
                    boundary["description"] for boundary in split_boundaries
                )
                or "窗口内无配置或作业段边界，按单一分段统计",
                "partitions": partitions,
                "window_metrics": {
                    "uplink": overall_uplink,
                    "downlink": overall_downlink,
                },
                "pair_completeness": {
                    "window_cycle_count": len(window_cycle_records),
                    "paired_eligible_cycle_count": len(eligible_window_cycles),
                    "paired_ratio": round(paired_ratio, 4),
                    "minimum_required_ratio": min_ratio,
                    "unpaired_cycles": unpaired_in_window,
                    "status": "ok" if paired_ratio >= min_ratio else "low_pair_completeness",
                },
                "grade": window_grade,
                "severity_rank": {"normal": 0, "degraded": 1, "interrupted": 2}[window_grade],
                "degradation_direction": window_direction,
                "critical_partition_ids": critical_partitions,
                "grading_evidence": [
                    {
                        "partition_id": partition["partition_id"],
                        "grade": partition["grade"],
                        "direction": partition["direction"],
                        "config_version": partition["config_version"],
                        "segment": partition["segment"],
                        "uplink_evaluation": partition["uplink_evaluation"],
                        "downlink_evaluation": partition["downlink_evaluation"],
                    }
                    for partition in partitions
                    if partition["partition_id"] in critical_partitions
                ],
            }
            all_windows.append(window)

    return all_windows


def windows_for_cycle(windows: list[dict[str, Any]], link_id: str, cycle_index: int) -> list[dict[str, Any]]:
    return [
        window
        for window in windows
        if window["link_id"] == link_id
        and int(window["start_cycle_index"]) <= cycle_index <= int(window["end_cycle_index"])
    ]
