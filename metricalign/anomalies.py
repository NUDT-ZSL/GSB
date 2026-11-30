"""滑窗异常区间识别（业务要求 3）。

三类异常：
- regression 指标回退：窗口均值相对前一窗口显著反向变化；
- instability 训练不稳定：同一步附近（滑窗内）一阶差分多次变号反复跳变；
- eval_missing 评估缺失：预期评估时间戳容差内没有 observed 评估记录。
"""

import numpy as np

from .alignment import _segment_of

DEFAULT_WINDOW = 5
DEFAULT_REGRESSION_REL = 0.10
DEFAULT_MIN_SIGN_CHANGES = 3
DEFAULT_JUMP_REL = 0.04
DEFAULT_EVAL_TOLERANCE = 1.0

HIGHER_IS_BETTER = {"accuracy": True, "loss": False}


def _merge_intervals(intervals):
    if not intervals:
        return []
    intervals = sorted(intervals)
    merged = [list(intervals[0])]
    for left, right in intervals[1:]:
        if left <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    return [(left, right) for left, right in merged]


def _higher_is_better(channel):
    return HIGHER_IS_BETTER.get(channel, True)


def detect_channel_anomalies(
    experiment,
    channel,
    window=DEFAULT_WINDOW,
    regression_rel=DEFAULT_REGRESSION_REL,
    min_sign_changes=DEFAULT_MIN_SIGN_CHANGES,
    jump_rel=DEFAULT_JUMP_REL,
):
    records = experiment.records
    values = np.array(
        [record.values.get(channel) for record in records], dtype=float
    )
    steps = np.array([record.step for record in records], dtype=int)
    times = np.array([record.time for record in records], dtype=float)
    valid = np.isfinite(values)
    findings = []
    if int(valid.sum()) < window + 1:
        return findings

    valid_idx = np.where(valid)[0]
    valid_values = values[valid_idx]
    higher_is_better = _higher_is_better(channel)
    regression_runs = []
    instability_runs = []

    for pos in range(window, len(valid_idx)):
        current_indices = valid_idx[pos - window + 1 : pos + 1]
        previous_indices = valid_idx[pos - window : pos]
        current_mean = float(np.mean(values[current_indices]))
        previous_mean = float(np.mean(values[previous_indices]))
        scale = max(abs(previous_mean), 1e-12)
        relative_change = (current_mean - previous_mean) / scale
        is_regression = (
            relative_change <= -regression_rel
            if higher_is_better
            else relative_change >= regression_rel
        )
        point_change = (
            float(values[current_indices][-1])
            - float(values[previous_indices][-1])
        ) / scale
        is_sharp_point_regression = (
            point_change <= -regression_rel
            if higher_is_better
            else point_change >= regression_rel
        )
        if is_regression or is_sharp_point_regression:
            regression_runs.append(
                (int(current_indices[0]), int(current_indices[-1]))
            )

        window_values = values[current_indices]
        differences = np.diff(window_values)
        signs = np.sign(differences)
        sign_changes = int(
            np.sum(
                (signs[:-1] * signs[1:]) < 0
            )
        )
        level_scale = max(abs(float(np.mean(window_values))), 1e-12)
        max_jump = (
            float(np.max(np.abs(differences))) if differences.size else 0.0
        )
        if (
            sign_changes >= min_sign_changes
            and max_jump >= jump_rel * level_scale
        ):
            instability_runs.append(
                (int(current_indices[0]), int(current_indices[-1]))
            )

    boundaries = list(experiment.eval_expected)
    for kind, runs, evidence_builder in (
        (
            "regression",
            regression_runs,
            lambda left, right: {
                "window": int(window),
                "regression_relative_threshold": float(regression_rel),
                "mean_at_start": float(np.mean(values[left : left + 1])),
                "mean_at_end": float(np.mean(values[right : right + 1])),
                "higher_is_better": bool(higher_is_better),
            },
        ),
        (
            "instability",
            instability_runs,
            lambda left, right: {
                "window": int(window),
                "min_sign_changes": int(min_sign_changes),
                "jump_relative_threshold": float(jump_rel),
                "observed_sign_changes": int(
                    np.sum(
                        np.sign(
                            np.diff(values[left : right + 1])
                        )[:-1]
                        * np.sign(np.diff(values[left : right + 1]))[1:]
                        < 0
                    )
                ),
                "max_relative_jump": float(
                    np.max(np.abs(np.diff(values[left : right + 1])))
                    / max(
                        abs(float(np.mean(values[left : right + 1]))),
                        1e-12,
                    )
                ),
            },
        ),
    ):
        for left, right in _merge_intervals(runs):
            findings.append(
                {
                    "experiment_id": experiment.experiment_id,
                    "data_version": experiment.data_version,
                    "type": kind,
                    "channel": channel,
                    "segment": int(
                        _segment_of(float(times[left]), boundaries)
                    ),
                    "start_step": int(steps[left]),
                    "end_step": int(steps[right]),
                    "start_time": float(times[left]),
                    "end_time": float(times[right]),
                    "evidence": evidence_builder(left, right),
                }
            )
    return findings


def detect_eval_missing(experiment, tolerance=DEFAULT_EVAL_TOLERANCE):
    findings = []
    observed = np.array(sorted(experiment.eval_observed), dtype=float)
    records = experiment.records
    boundaries = list(experiment.eval_expected)
    for expected_time in experiment.eval_expected:
        if observed.size:
            nearest = float(np.min(np.abs(observed - float(expected_time))))
        else:
            nearest = float("inf")
        if nearest > tolerance:
            nearest_record = min(
                range(len(records)),
                key=lambda idx: abs(float(records[idx].time) - float(expected_time)),
            )
            findings.append(
                {
                    "experiment_id": experiment.experiment_id,
                    "data_version": experiment.data_version,
                    "type": "eval_missing",
                    "channel": "evaluation",
                    "segment": int(
                        _segment_of(float(expected_time), boundaries)
                    ),
                    "start_step": int(records[nearest_record].step),
                    "end_step": int(records[nearest_record].step),
                    "start_time": float(expected_time),
                    "end_time": float(expected_time),
                    "evidence": {
                        "expected_time": float(expected_time),
                        "tolerance": float(tolerance),
                        "nearest_observed_distance": (
                            float(nearest) if np.isfinite(nearest) else None
                        ),
                    },
                }
            )
    return findings


def detect_all(
    experiments,
    window=DEFAULT_WINDOW,
    regression_rel=DEFAULT_REGRESSION_REL,
    min_sign_changes=DEFAULT_MIN_SIGN_CHANGES,
    eval_tolerance=DEFAULT_EVAL_TOLERANCE,
):
    results = {}
    for experiment in experiments:
        findings = []
        for channel in experiment.channels:
            findings.extend(
                detect_channel_anomalies(
                    experiment,
                    channel,
                    window=window,
                    regression_rel=regression_rel,
                    min_sign_changes=min_sign_changes,
                )
            )
        findings.extend(detect_eval_missing(experiment, eval_tolerance))
        findings.sort(
            key=lambda item: (
                item["type"],
                item["channel"],
                item["start_time"],
                item["end_time"],
            )
        )
        results[experiment.experiment_id] = findings
    return results

