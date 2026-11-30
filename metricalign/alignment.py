"""统一步号轴、逻辑时间轴映射与评估事件分段（业务要求 1、2 的对齐部分）。"""

import numpy as np


def build_alignment_map(experiment):
    """输出每个实验的统一步号轴与逻辑时间轴逐点映射。"""
    records = experiment.records
    steps = [record.step for record in records]
    times = [float(record.time) for record in records]
    boundaries = [boundary for boundary in experiment.eval_expected if times]
    segments = [
        _segment_of(time_value, boundaries) for time_value in times
    ]
    return {
        "experiment_id": experiment.experiment_id,
        "data_version": experiment.data_version,
        "unified_step_axis": steps,
        "logical_time_axis": times,
        "point_map": [
            {
                "index": index,
                "step": record.step,
                "time": float(record.time),
                "segment": segments[index],
                "eval_observed": bool(record.eval_observed),
            }
            for index, record in enumerate(records)
        ],
        "eval_boundaries": [float(boundary) for boundary in boundaries],
        "record_count": len(records),
    }


def _segment_of(time_value, boundaries):
    segment = 0
    for boundary in boundaries:
        if time_value >= boundary:
            segment += 1
        else:
            break
    return segment


def build_common_time_grid(experiments):
    """以全部评估事件为分段边界，并补入各实验起止点形成公共逻辑时间刻度。"""
    boundary_set = set()
    starts = []
    ends = []
    for experiment in experiments:
        if not experiment.records:
            continue
        starts.append(float(experiment.records[0].time))
        ends.append(float(experiment.records[-1].time))
        boundary_set.update(float(t) for t in experiment.eval_expected)
    grid = sorted(boundary_set | set(starts) | set(ends))
    return {
        "grid": [float(value) for value in grid],
        "eval_boundaries": sorted(float(value) for value in boundary_set),
        "start": float(min(starts)) if starts else 0.0,
        "end": float(max(ends)) if ends else 0.0,
    }


def channel_series(experiment, channel):
    """返回 (时间, 值)，缺失值不参与插值锚点。"""
    times = np.array(
        [record.time for record in experiment.records], dtype=float
    )
    values = np.array(
        [record.values.get(channel) for record in experiment.records],
        dtype=float,
    )
    valid = np.isfinite(values)
    return times, values, valid


def interp_on_grid(times, values, valid, grid):
    """在公共刻度上线性插值；区间外按最近有效值填充，全程缺失返回全 NaN。"""
    grid = np.asarray(grid, dtype=float)
    if not np.any(valid):
        return np.full(grid.shape, np.nan, dtype=float)
    anchor_times = times[valid]
    anchor_values = values[valid]
    result = np.interp(grid, anchor_times, anchor_values)
    result[grid < anchor_times[0]] = anchor_values[0]
    result[grid > anchor_times[-1]] = anchor_values[-1]
    return result


def coverage_mask(times, grid):
    """标记公共刻度上该实验真正有记录覆盖的区间。"""
    grid = np.asarray(grid, dtype=float)
    if times.size == 0:
        return np.zeros(grid.shape, dtype=bool)
    return (grid >= float(times[0])) & (grid <= float(times[-1]))


def segment_labels(times, boundaries):
    return np.array(
        [_segment_of(float(time_value), list(boundaries)) for time_value in times],
        dtype=int,
    )

