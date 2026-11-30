"""按数据版本与超参数分组的差异表和置信区间（业务要求 4）。"""

import numpy as np

from .alignment import (
    _segment_of,
    channel_series,
    coverage_mask,
    interp_on_grid,
)
from .anomalies import HIGHER_IS_BETTER
from .models import stable_seed, to_native


def hyperparam_key(experiment):
    """把超参数集合规范化为稳定字符串键。"""
    items = sorted(
        (str(name), str(value)) for name, value in experiment.hyperparams.items()
    )
    return ";".join(f"{name}={value}" for name, value in items)


def _trapezoid_area(x_values, y_values):
    x_values = np.asarray(x_values, dtype=float)
    y_values = np.asarray(y_values, dtype=float)
    if x_values.size < 2:
        return 0.0
    widths = np.diff(x_values)
    return float(np.sum(widths * (y_values[:-1] + y_values[1:]) * 0.5))


def _bootstrap_ci(samples, key_text, iterations=1000, confidence=0.95):
    samples = np.asarray(samples, dtype=float)
    if samples.size == 0:
        return {"low": None, "high": None, "method": "no_sample"}
    if samples.size == 1:
        only = float(samples[0])
        return {"low": only, "high": only, "method": "single_segment"}
    rng = np.random.default_rng(stable_seed(key_text))
    means = np.empty(iterations, dtype=float)
    for index in range(iterations):
        draw = rng.integers(0, samples.size, size=samples.size)
        means[index] = float(np.mean(samples[draw]))
    alpha = (1.0 - confidence) * 0.5
    return {
        "low": float(np.quantile(means, alpha)),
        "high": float(np.quantile(means, 1.0 - alpha)),
        "method": "percentile_bootstrap",
        "iterations": int(iterations),
        "confidence": float(confidence),
    }


def _curve_on_grid(experiment, channel, grid):
    times, values, valid = channel_series(experiment, channel)
    curve = interp_on_grid(times, values, valid, grid)
    mask = coverage_mask(times, grid)
    return curve, mask


def _pair_channel_metrics(
    left_exp,
    right_exp,
    channel,
    grid,
    boundaries,
    anomalies_by_experiment,
):
    grid = np.asarray(grid, dtype=float)
    left_curve, left_mask = _curve_on_grid(left_exp, channel, grid)
    right_curve, right_mask = _curve_on_grid(right_exp, channel, grid)
    overlap = left_mask & right_mask & np.isfinite(left_curve) & np.isfinite(
        right_curve
    )
    if int(np.count_nonzero(overlap)) < 2:
        return None
    labels = np.array(
        [_segment_of(float(point), list(boundaries)) for point in grid],
        dtype=int,
    )
    difference = right_curve - left_curve
    segments = []
    for segment in sorted(int(label) for label in np.unique(labels[overlap])):
        in_segment = overlap & (labels == segment)
        if int(np.count_nonzero(in_segment)) < 2:
            continue
        segment_x = grid[in_segment]
        segment_diff = difference[in_segment]
        area = _trapezoid_area(segment_x, segment_diff)
        duration = float(segment_x[-1] - segment_x[0])
        segments.append(
            {
                "segment": segment,
                "point_count": int(np.count_nonzero(in_segment)),
                "mean_diff": float(np.mean(segment_diff)),
                "area_diff": area,
                "duration": duration,
                "area_diff_per_time": area / duration if duration > 0 else area,
            }
        )
    if not segments:
        return None

    mean_samples = np.array([item["mean_diff"] for item in segments], dtype=float)
    area_samples = np.array(
        [item["area_diff_per_time"] for item in segments], dtype=float
    )
    pair_key = (
        f"{left_exp.experiment_id}|{right_exp.experiment_id}|{channel}"
    )
    unstable_channels = set()
    for experiment in (left_exp, right_exp):
        for anomaly in anomalies_by_experiment.get(experiment.experiment_id, []):
            if anomaly["type"] in ("regression", "instability"):
                unstable_channels.add(
                    (experiment.experiment_id, anomaly["channel"])
                )
    attributed_to_training = any(
        (experiment_id, channel) in unstable_channels
        for experiment_id in (left_exp.experiment_id, right_exp.experiment_id)
    )
    return {
        "channel": channel,
        "higher_is_better": bool(HIGHER_IS_BETTER.get(channel, True)),
        "segments": to_native(segments),
        "mean_diff": float(np.mean(mean_samples)),
        "area_diff_per_time": float(np.mean(area_samples)),
        "mean_diff_ci": _bootstrap_ci(mean_samples, pair_key + "|mean"),
        "area_diff_ci": _bootstrap_ci(area_samples, pair_key + "|area"),
        "attribution": (
            "training_stability"
            if attributed_to_training
            else "data_version_comparison"
        ),
    }


def build_difference_table(
    experiments, common_grid, anomalies_by_experiment
):
    """输出同数据版本内、以超参数组合为单位的两两差异表。"""
    grid = common_grid["grid"]
    boundaries = common_grid["eval_boundaries"]
    grouped = {}
    for experiment in experiments:
        grouped.setdefault(experiment.data_version, []).append(experiment)

    table = []
    for data_version in sorted(grouped):
        members = sorted(
            grouped[data_version], key=lambda item: hyperparam_key(item)
        )
        for left_index in range(len(members)):
            for right_index in range(left_index + 1, len(members)):
                left_exp = members[left_index]
                right_exp = members[right_index]
                for channel in sorted(set(left_exp.channels) & set(right_exp.channels)):
                    metric = _pair_channel_metrics(
                        left_exp,
                        right_exp,
                        channel,
                        grid,
                        boundaries,
                        anomalies_by_experiment,
                    )
                    if metric is None:
                        continue
                    table.append(
                        {
                            "data_version": data_version,
                            "experiment_a": left_exp.experiment_id,
                            "experiment_b": right_exp.experiment_id,
                            "hyperparams_a": to_native(left_exp.hyperparams),
                            "hyperparams_b": to_native(right_exp.hyperparams),
                            "hyperparam_key_a": hyperparam_key(left_exp),
                            "hyperparam_key_b": hyperparam_key(right_exp),
                            **metric,
                        }
                    )
    table.sort(
        key=lambda item: (
            item["data_version"],
            item["experiment_a"],
            item["experiment_b"],
            item["channel"],
        )
    )
    return table


def build_version_switch_attribution(experiments, common_grid):
    """同一超参数跨数据版本的差异，显式归因为 data_version_switch。"""
    grid = common_grid["grid"]
    boundaries = common_grid["eval_boundaries"]
    by_key = {}
    for experiment in experiments:
        by_key.setdefault(hyperparam_key(experiment), []).append(experiment)
    rows = []
    for key in sorted(by_key):
        members = sorted(by_key[key], key=lambda item: item.data_version)
        for left_index in range(len(members)):
            for right_index in range(left_index + 1, len(members)):
                left_exp, right_exp = members[left_index], members[right_index]
                if left_exp.data_version == right_exp.data_version:
                    continue
                for channel in sorted(set(left_exp.channels) & set(right_exp.channels)):
                    metric = _pair_channel_metrics(
                        left_exp,
                        right_exp,
                        channel,
                        grid,
                        boundaries,
                        {},
                    )
                    if metric is None:
                        continue
                    metric["attribution"] = "data_version_switch"
                    rows.append(
                        {
                            "data_version": (
                                f"{left_exp.data_version}->"
                                f"{right_exp.data_version}"
                            ),
                            "experiment_a": left_exp.experiment_id,
                            "experiment_b": right_exp.experiment_id,
                            "hyperparams_a": to_native(left_exp.hyperparams),
                            "hyperparams_b": to_native(right_exp.hyperparams),
                            "hyperparam_key_a": key,
                            "hyperparam_key_b": key,
                            **metric,
                        }
                    )
    rows.sort(
        key=lambda item: (
            item["data_version"],
            item["experiment_a"],
            item["experiment_b"],
            item["channel"],
        )
    )
    return rows

