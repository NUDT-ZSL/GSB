"""同节点同阶段标识、跨作业的并发重叠区间识别与资源归因。"""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction

from .common import RESOURCE_TYPES, Sample, Stage, byte_key


def _overlap(left: Stage, right: Stage) -> tuple[int, int] | None:
    if not (left.is_valid_interval and right.is_valid_interval):
        return None
    start = max(left.start, right.start)
    end = min(left.end, right.end)
    if end > start:
        return start, end
    return None


def _interval_average(samples_by_time: dict, start: int, end: int) -> dict:
    """区间 [start, end) 内各资源的平均使用量；缺口时刻不参与均值。

    返回整数值（四舍五入）与精确分数字符串，便于核对。
    """
    totals = {resource: 0 for resource in RESOURCE_TYPES}
    count = 0
    for timestamp in range(start, end):
        sample = samples_by_time.get(timestamp)
        if sample is None:
            continue
        count += 1
        for resource in RESOURCE_TYPES:
            totals[resource] += sample.values.get(resource, 0)
    averages = {}
    exact = {}
    for resource in RESOURCE_TYPES:
        if count == 0:
            averages[resource] = 0
            exact[resource] = "0/1"
            continue
        fraction = Fraction(totals[resource], count)
        scaled = fraction * 1000
        rounded = scaled.numerator // scaled.denominator
        if (scaled.numerator % scaled.denominator) * 2 >= scaled.denominator:
            rounded += 1
        averages[resource] = rounded
        exact[resource] = f"{fraction.numerator}/{fraction.denominator}"
    return {"average_permille_scaled": averages, "average_exact_fraction": exact, "observed_slots": count}


def detect_contention(stages: list[Stage], samples: list[Sample]) -> dict:
    samples_by_node_time: dict[str, dict[int, Sample]] = defaultdict(dict)
    for sample in samples:
        samples_by_node_time[sample.node_id][sample.t] = sample

    grouped: dict[tuple[str, str], list[Stage]] = defaultdict(list)
    for stage in stages:
        grouped[(stage.node_id, stage.stage_id)].append(stage)

    intervals: list[dict] = []
    group_counter: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for (node_id, stage_id), peers in sorted(
        grouped.items(), key=lambda pair: (byte_key(pair[0][0]), byte_key(pair[0][1]))
    ):
        by_job: dict[str, Stage] = {}
        for stage in peers:
            by_job.setdefault(stage.job_id, stage)
        jobs = sorted(by_job, key=byte_key)
        if len(jobs) < 2:
            continue
        for index, left_job in enumerate(jobs):
            for right_job in jobs[index + 1:]:
                overlap = _overlap(by_job[left_job], by_job[right_job])
                if overlap is None:
                    continue
                start, end = overlap
                average = _interval_average(samples_by_node_time.get(node_id, {}), start, end)
                active_resources = sorted(
                    resource
                    for resource in RESOURCE_TYPES
                    if average["average_permille_scaled"][resource] > 0
                )
                intervals.append(
                    {
                        "node_id": node_id,
                        "stage_id": stage_id,
                        "job_pair": [left_job, right_job],
                        "start": start,
                        "end": end,
                        "duration": end - start,
                        "resource_attribution": active_resources,
                        "average_usage": average,
                    }
                )
                group_counter[node_id][by_job[left_job].group_id] += 1
                group_counter[node_id][by_job[right_job].group_id] += 1

    intervals.sort(
        key=lambda row: (
            byte_key(row["node_id"]),
            row["start"],
            row["end"],
            byte_key(row["stage_id"]),
            byte_key(row["job_pair"][0]),
            byte_key(row["job_pair"][1]),
        )
    )
    for index, row in enumerate(intervals):
        row["contention_id"] = f"C{index + 1:03d}"

    contention_frequency = {
        node_id: {group_id: counts[group_id] for group_id in sorted(counts, key=byte_key)}
        for node_id, counts in sorted(group_counter.items(), key=lambda item: byte_key(item[0]))
    }
    union_duration = _union_duration(intervals)
    return {
        "intervals": intervals,
        "contention_frequency": contention_frequency,
        "contention_union_duration": union_duration,
    }


def _union_duration(intervals: list[dict]) -> dict:
    by_node: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for row in intervals:
        by_node[row["node_id"]].append((row["start"], row["end"]))
    result = {}
    for node_id, spans in by_node.items():
        spans.sort()
        merged: list[tuple[int, int]] = []
        for start, end in spans:
            if not merged or start > merged[-1][1]:
                merged.append([start, end])
            else:
                merged[-1][1] = max(merged[-1][1], end)
        result[node_id] = sum(end - start for start, end in merged)
    return result
