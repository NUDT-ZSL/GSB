"""评估事件分段后的保序降采样与降采样账目（业务要求 2）。

保序：输出点的下标严格升序，绝不重排。
强制保留：首尾点、局部峰谷、二阶差分变号的拐点、评估事件前后窗口内最近点。
预算填充：强制点少于预算时，反复加入相邻保留点之间三角面积最大的候选点，
平局取下标最小者，保证结果完全确定。
"""

import numpy as np

from .models import to_native


def _local_extrema(values):
    indices = set()
    for idx in range(1, len(values) - 1):
        if not np.isfinite(values[idx]):
            continue
        left, right = values[idx - 1], values[idx + 1]
        if not (np.isfinite(left) and np.isfinite(right)):
            continue
        if values[idx] > left and values[idx] > right:
            indices.add(idx)
        elif values[idx] < left and values[idx] < right:
            indices.add(idx)
    return indices


def _inflection_points(values):
    indices = set()
    finite = np.isfinite(values)
    if values.size < 4:
        return indices
    second_diff = np.full(values.size, np.nan)
    for idx in range(1, values.size - 1):
        if finite[idx - 1 : idx + 2].all():
            second_diff[idx] = (
                values[idx + 1] - 2 * values[idx] + values[idx - 1]
            )
    for idx in range(2, values.size - 1):
        left, right = second_diff[idx - 1], second_diff[idx]
        if np.isfinite(left) and np.isfinite(right) and left * right < 0:
            indices.add(idx)
    return indices


def _eval_window_indices(times, eval_times, window):
    indices = set()
    for boundary in eval_times:
        distances = np.abs(times - float(boundary))
        nearest = int(np.argmin(distances))
        if distances[nearest] <= window:
            indices.add(nearest)
    return indices


def _triangle_area(values, left, middle, right):
    return abs(
        (right - left) * (values[left] - values[middle])
        - (left - middle) * (values[right] - values[left])
    ) * 0.5


def _greedy_fill(values, kept, budget):
    kept = sorted(kept)
    finite_indices = {idx for idx in range(values.size) if np.isfinite(values[idx])}
    while len(kept) < budget:
        best_index = None
        best_area = -1.0
        for slot in range(len(kept) - 1):
            left, right = kept[slot], kept[slot + 1]
            for middle in range(left + 1, right):
                if middle in kept or middle not in finite_indices:
                    continue
                area = _triangle_area(values, left, middle, right)
                if area > best_area or (
                    area == best_area
                    and (best_index is None or middle < best_index)
                ):
                    best_area = area
                    best_index = middle
        if best_index is None:
            break
        kept.append(best_index)
        kept.sort()
    return kept


def _dropped_runs(records, kept):
    kept_set = set(kept)
    runs = []
    start = None
    for idx in range(len(records)):
        if idx not in kept_set and start is None:
            start = idx
        if idx in kept_set and start is not None:
            runs.append((start, idx - 1))
            start = None
    if start is not None:
        runs.append((start, len(records) - 1))
    return [
        {
            "start_index": left,
            "end_index": right,
            "start_step": records[left].step,
            "end_step": records[right].step,
            "start_time": float(records[left].time),
            "end_time": float(records[right].time),
            "dropped_count": right - left + 1,
        }
        for left, right in runs
    ]


def downsample_experiment(experiment, budget, eval_window=1.0):
    """对实验的每个通道执行保序降采样并生成账目。"""
    if budget < 2:
        raise ValueError("采样预算 budget 必须 >= 2")
    records = experiment.records
    times = np.array([record.time for record in records], dtype=float)
    eval_times = sorted(
        set(
            [float(t) for t in experiment.eval_expected]
            + [float(t) for t in experiment.eval_observed]
        )
    )
    account = {
        "experiment_id": experiment.experiment_id,
        "data_version": experiment.data_version,
        "budget": int(budget),
        "eval_window": float(eval_window),
        "channels": {},
    }
    for channel in experiment.channels:
        values = np.array(
            [record.values.get(channel) for record in records], dtype=float
        )
        finite_positions = [
            idx for idx in range(values.size) if np.isfinite(values[idx])
        ]
        if not finite_positions:
            account["channels"][channel] = {
                "original_count": int(values.size),
                "kept_count": 0,
                "kept_indices": [],
                "kept_steps": [],
                "kept_times": [],
                "kept_values": [],
                "mandatory_indices": [],
                "added_indices": [],
                "budget_overflow": False,
                "note": "channel_has_no_finite_value",
                "dropped_intervals": _dropped_runs(records, set()),
            }
            continue

        mandatory = set()
        mandatory.add(finite_positions[0])
        mandatory.add(finite_positions[-1])
        mandatory |= _local_extrema(values)
        mandatory |= _inflection_points(values)
        mandatory |= _eval_window_indices(times, eval_times, eval_window)
        mandatory = {idx for idx in mandatory if np.isfinite(values[idx])}

        overflow = len(mandatory) > budget
        if overflow:
            kept = sorted(mandatory)
            added = []
        else:
            kept = _greedy_fill(values, set(mandatory), budget)
            added = sorted(set(kept) - mandatory)

        account["channels"][channel] = {
            "original_count": int(values.size),
            "kept_count": int(len(kept)),
            "kept_indices": [int(idx) for idx in kept],
            "kept_steps": [int(records[idx].step) for idx in kept],
            "kept_times": [float(times[idx]) for idx in kept],
            "kept_values": [float(values[idx]) for idx in kept],
            "mandatory_indices": [int(idx) for idx in sorted(mandatory)],
            "added_indices": [int(idx) for idx in added],
            "budget_overflow": bool(overflow),
            "note": "ok",
            "dropped_intervals": to_native(_dropped_runs(records, set(kept))),
        }
    return account

