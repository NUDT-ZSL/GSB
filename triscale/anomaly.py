"""Robust baseline anomaly detection over historical task statistics."""

from __future__ import annotations

from typing import Any

import numpy as np

from .features import extract_features


LABEL_DESCRIPTIONS = {
    "numerical_anomaly": "浮点异常次数显著高于跨任务基线",
    "resource_overdeclaration": "CPU/GPU/内存声明显著高于实际历史峰值或同类基线",
    "duration_outlier": "历史时长 P90 显著偏离跨任务基线",
    "memory_outlier": "峰值显存 P90 显著偏离跨任务基线",
}


def _median_mad(values: list[float], floor: float) -> dict[str, float]:
    array = np.asarray(values, dtype=np.float64)
    median = float(np.median(array))
    mad = float(np.median(np.abs(array - median)))
    robust_scale = max(1.4826 * mad, floor, abs(median) * 1e-6)
    return {
        "median": median,
        "mad": mad,
        "robust_scale": robust_scale,
        "p25": float(np.percentile(array, 25)),
        "p75": float(np.percentile(array, 75)),
        "min": float(array.min()),
        "max": float(array.max()),
    }


def _z_score(value: float, baseline: dict[str, float]) -> float:
    return (value - baseline["median"]) / baseline["robust_scale"]


def detect_anomalies(
    tasks: list[dict[str, Any]],
    *,
    z_threshold: float = 3.5,
) -> dict[str, Any]:
    """Detect numerical, declaration, duration, and memory anomalies.

    Baselines use the median and MAD across tasks. Absolute floors avoid a
    zero-MAD denominator (for example when almost every task has zero observed
    floating-point exceptions).
    """

    features = extract_features(tasks)
    metrics = {
        "exception_total": {
            "floor": 1.0,
            "label": "numerical_anomaly",
            "minimum_observed": 3.0,
        },
        "duration_p90_ms": {
            "floor": 0.5,
            "label": "duration_outlier",
            "minimum_observed": 0.0,
        },
        "peak_gpu_p90_mb": {
            "floor": 0.5,
            "label": "memory_outlier",
            "minimum_observed": 0.0,
        },
        "gpu_overprovision_ratio": {
            "floor": 0.05,
            "label": "resource_overdeclaration",
            "minimum_observed": 2.0,
        },
        "host_overprovision_ratio": {
            "floor": 0.05,
            "label": "resource_overdeclaration",
            "minimum_observed": 2.0,
        },
        "cpu_per_matrix_dim": {
            "floor": 0.01,
            "label": "resource_overdeclaration",
            "minimum_observed": 0.0,
        },
    }

    values: dict[str, list[float]] = {name: [] for name in metrics}
    for task, row in zip(tasks, features, strict=True):
        gpu_p50 = row["history_gpu_memory_p50_mb"]
        host_p50 = float(
            np.percentile(task["history"]["peak_host_memory_mb"], 50)
        )
        duration_p90 = row["history_duration_p90_ms"]
        peak_gpu_p90 = row["history_gpu_memory_p90_mb"]
        values["exception_total"].append(row["history_exception_count_total"])
        values["duration_p90_ms"].append(duration_p90)
        values["peak_gpu_p90_mb"].append(peak_gpu_p90)
        values["gpu_overprovision_ratio"].append(
            row["declared_gpu_memory_mb"] / max(gpu_p50, 1e-12)
        )
        values["host_overprovision_ratio"].append(
            row["declared_host_memory_mb"] / max(host_p50, 1e-12)
        )
        values["cpu_per_matrix_dim"].append(
            row["declared_cpu_cores"] / max(row["matrix_size"], 1.0)
        )

    baselines = {
        name: _median_mad(values[name], spec["floor"])
        for name, spec in metrics.items()
    }
    for name, baseline in baselines.items():
        baseline["z_threshold"] = float(z_threshold)
        baseline["floor"] = float(metrics[name]["floor"])

    results: list[dict[str, Any]] = []
    for task, row in zip(tasks, features, strict=True):
        task_values = {
            "exception_total": row["history_exception_count_total"],
            "duration_p90_ms": row["history_duration_p90_ms"],
            "peak_gpu_p90_mb": row["history_gpu_memory_p90_mb"],
            "gpu_overprovision_ratio": (
                row["declared_gpu_memory_mb"]
                / max(row["history_gpu_memory_p50_mb"], 1e-12)
            ),
            "host_overprovision_ratio": (
                row["declared_host_memory_mb"]
                / max(
                    float(np.percentile(task["history"]["peak_host_memory_mb"], 50)),
                    1e-12,
                )
            ),
            "cpu_per_matrix_dim": (
                row["declared_cpu_cores"] / max(row["matrix_size"], 1.0)
            ),
        }
        labels: list[str] = []
        evidence: list[dict[str, Any]] = []
        for name, spec in metrics.items():
            observed = task_values[name]
            baseline = baselines[name]
            z_score = _z_score(observed, baseline)
            triggered = (
                z_score > z_threshold
                and observed >= spec["minimum_observed"]
            )
            if not triggered:
                continue
            label = spec["label"]
            if label not in labels:
                labels.append(label)
            evidence.append(
                {
                    "label": label,
                    "metric": name,
                    "observed": float(observed),
                    "baseline_median": baseline["median"],
                    "baseline_mad": baseline["mad"],
                    "robust_scale": baseline["robust_scale"],
                    "robust_z": float(z_score),
                    "z_threshold": float(z_threshold),
                    "minimum_observed": float(spec["minimum_observed"]),
                    "rule": (
                        f"robust_z > {z_threshold:g} and observed >= "
                        f"{spec['minimum_observed']:g}"
                    ),
                }
            )

        if len(labels) > 1:
            primary_label = "multiple_anomalies"
        elif labels:
            primary_label = labels[0]
        else:
            primary_label = "normal"
        results.append(
            {
                "task_id": task["task_id"],
                "primary_label": primary_label,
                "labels": labels,
                "evidence": evidence,
                "descriptions": {
                    label: LABEL_DESCRIPTIONS[label] for label in labels
                },
            }
        )

    return {
        "method": "cross_task_median_mad_robust_z",
        "z_threshold": float(z_threshold),
        "baselines": baselines,
        "results": results,
    }
