"""推荐运行排序与不可比实验排除（业务要求 5）。"""

import numpy as np

from .alignment import channel_series, interp_on_grid
from .anomalies import HIGHER_IS_BETTER
from .compare import hyperparam_key
from .models import to_native

RANK_CHANNELS = ("accuracy", "loss")


def _final_score(experiment, common_grid):
    """把最终准确率/损失归一为越大越好的 [0,1] 指标得分。"""
    grid = np.asarray(common_grid["grid"], dtype=float)
    pieces = []
    for channel in RANK_CHANNELS:
        if channel not in experiment.channels:
            continue
        times, values, valid = channel_series(experiment, channel)
        if not np.any(valid):
            continue
        curve = interp_on_grid(times, values, valid, grid)
        final_value = float(curve[-1])
        higher_is_better = HIGHER_IS_BETTER.get(channel, True)
        anchor = max(abs(float(np.nanmean(curve))), 1e-12)
        normalized = (
            final_value / (anchor + abs(final_value))
            if higher_is_better
            else -final_value / (anchor + abs(final_value))
        )
        normalized = (normalized + 1.0) / 2.0
        pieces.append(np.clip(normalized, 0.0, 1.0))
    if not pieces:
        return 0.0
    return float(np.mean(pieces))


def build_ranking(experiments, common_grid, anomalies_by_experiment, difference_rows):
    grouped = {}
    for experiment in experiments:
        grouped.setdefault(experiment.data_version, []).append(experiment)

    comparable_hyperparams = set()
    for row in difference_rows:
        comparable_hyperparams.add(row["hyperparam_key_a"])
        comparable_hyperparams.add(row["hyperparam_key_b"])

    excluded = []
    entries = []
    for experiment in sorted(
        experiments, key=lambda item: (item.data_version, item.experiment_id)
    ):
        findings = anomalies_by_experiment.get(experiment.experiment_id, [])
        eval_missing = [item for item in findings if item["type"] == "eval_missing"]
        expected_count = len(experiment.eval_expected)
        observed_count = len(experiment.eval_observed)
        if eval_missing:
            excluded.append(
                {
                    "experiment_id": experiment.experiment_id,
                    "data_version": experiment.data_version,
                    "hyperparams": to_native(experiment.hyperparams),
                    "comparable": False,
                    "reason": "eval_missing_prevents_fair_comparison",
                    "missing_eval_count": len(eval_missing),
                    "expected_eval_count": expected_count,
                    "observed_eval_count": observed_count,
                    "missing_segments": sorted(
                        int(item["segment"]) for item in eval_missing
                    ),
                }
            )
            continue

        anomaly_count = len(findings)
        denominator = max(expected_count, 1)
        anomaly_ratio = min(1.0, anomaly_count / denominator)
        final_score = _final_score(experiment, common_grid)
        key = hyperparam_key(experiment)
        cross_version_coverage = _cross_version_coverage(
            experiment, experiments
        )
        cross_version_score = 0.5 * cross_version_coverage + (
            0.5 if key in comparable_hyperparams else 0.0
        )
        composite = (
            0.6 * final_score
            + 0.25 * (1.0 - anomaly_ratio)
            + 0.15 * cross_version_score
        )
        entries.append(
            {
                "experiment_id": experiment.experiment_id,
                "data_version": experiment.data_version,
                "hyperparams": to_native(experiment.hyperparams),
                "hyperparam_key": key,
                "comparable": True,
                "final_metric_score": float(final_score),
                "anomaly_count": int(anomaly_count),
                "expected_eval_count": int(expected_count),
                "anomaly_ratio": float(anomaly_ratio),
                "cross_version_score": float(cross_version_score),
                "cross_version_coverage": float(cross_version_coverage),
                "composite_score": float(composite),
            }
        )

    ordered = sorted(
        entries,
        key=lambda item: (
            -item["composite_score"],
            item["data_version"],
            item["experiment_id"],
        ),
    )
    for rank, entry in enumerate(ordered, start=1):
        entry["rank"] = rank

    per_version = {}
    for data_version in sorted(grouped):
        version_entries = [
            item for item in ordered if item["data_version"] == data_version
        ]
        for rank, entry in enumerate(version_entries, start=1):
            entry.setdefault("rank_within_version", rank)
        per_version[data_version] = [
            {
                "rank": rank,
                "experiment_id": entry["experiment_id"],
                "composite_score": entry["composite_score"],
            }
            for rank, entry in enumerate(version_entries, start=1)
        ]

    excluded.sort(key=lambda item: item["experiment_id"])
    return {
        "overall_ranking": ordered,
        "ranking_by_version": per_version,
        "excluded": excluded,
        "weights": {
            "final_metric": 0.6,
            "anomaly_ratio": 0.25,
            "cross_version": 0.15,
        },
    }


def _cross_version_coverage(experiment, all_experiments):
    own_key = hyperparam_key(experiment)
    versions = {
        item.data_version
        for item in all_experiments
        if hyperparam_key(item) == own_key
    }
    all_versions = {item.data_version for item in all_experiments}
    if not all_versions:
        return 0.0
    return len(versions) / len(all_versions)

