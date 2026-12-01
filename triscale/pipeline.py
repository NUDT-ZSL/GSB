"""End-to-end reproducible analysis pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .anomaly import detect_anomalies
from .cost_model import fit_and_predict
from .features import extract_features
from .generator import (
    GeneratorConfig,
    generate_dataset,
    validate_dataset,
    write_dataset,
)
from .kernel import solve_task_adaptive
from .scheduling import build_schedule_and_recommendations
from .stability import assess_stability
from .storage import save_results


def _counts(values: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def _write_json(payload: dict[str, Any], path: Path) -> None:
    path.write_text(
        json.dumps(
            payload,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )


def run_pipeline(
    *,
    config: GeneratorConfig | None = None,
    dataset: dict[str, Any] | None = None,
    output_dir: str | Path | None = "outputs",
    initial_scale: float = 128.0,
    block_size: int = 8,
    min_scale: float = 1.0e-4,
    max_scale: float = 2.0**24,
    growth_interval: int = 3,
) -> dict[str, Any]:
    """Generate/load inputs, model costs, detect anomalies, and solve tasks."""

    if dataset is None:
        dataset = generate_dataset(config)
    validate_dataset(dataset)
    tasks = dataset["tasks"]
    if not tasks:
        raise ValueError("dataset has no tasks")

    features = extract_features(tasks)
    model, costs = fit_and_predict(features)
    anomaly_report = detect_anomalies(tasks)
    anomaly_by_id = {
        item["task_id"]: item for item in anomaly_report["results"]
    }

    kernel_results: list[dict[str, Any]] = []
    stability_results: list[dict[str, Any]] = []
    for task in tasks:
        kernel_result = solve_task_adaptive(
            task,
            initial_scale=initial_scale,
            min_scale=min_scale,
            max_scale=max_scale,
            growth_interval=growth_interval,
            block_size=block_size,
        )
        kernel_results.append(kernel_result)
        stability_results.append(
            assess_stability(task["task_id"], kernel_result)
        )

    schedule, recommendations = build_schedule_and_recommendations(
        tasks,
        features,
        costs,
        anomaly_report["results"],
        stability_results,
    )

    merged_tasks: list[dict[str, Any]] = []
    for task, feature, cost, kernel_result, stability, recommendation in zip(
        tasks,
        features,
        costs,
        kernel_results,
        stability_results,
        recommendations,
        strict=True,
    ):
        merged_tasks.append(
            {
                "task_id": task["task_id"],
                "dependencies": list(task["dependencies"]),
                "declared": dict(task["declared"]),
                "features": feature,
                "cost": cost,
                "history_anomaly": anomaly_by_id[task["task_id"]],
                "kernel": {
                    "solution": kernel_result["solution"],
                    "exception_counts": kernel_result["exception_counts"],
                    "matrix_dtype": kernel_result["matrix_dtype"],
                    "accumulator_dtype": kernel_result["accumulator_dtype"],
                    "triangular": kernel_result["triangular"],
                    "matrix_size": kernel_result["matrix_size"],
                    "block_size": kernel_result["block_size"],
                    "solved": kernel_result["scaling"]["solved"],
                    "overflow_free_solution": kernel_result["scaling"][
                        "overflow_free_solution"
                    ],
                },
                "stability": stability,
                "scaling": kernel_result["scaling"],
                "recommendation": recommendation,
            }
        )

    all_labels = [
        label
        for task in merged_tasks
        for label in task["history_anomaly"]["labels"]
    ]
    summary = {
        "tasks": len(merged_tasks),
        "history_anomaly_label_counts": _counts(all_labels),
        "tasks_with_history_anomaly": sum(
            bool(task["history_anomaly"]["labels"]) for task in merged_tasks
        ),
        "stability_level_counts": _counts(
            [task["stability"]["level"] for task in merged_tasks]
        ),
        "recommendation_category_counts": _counts(
            [task["recommendation"]["category"] for task in merged_tasks]
        ),
        "total_predicted_cost_ms": float(
            sum(task["cost"]["predicted_cost_ms"] for task in merged_tasks)
        ),
        "total_ci95_high_ms": float(
            sum(task["cost"]["ci95_high_ms"] for task in merged_tasks)
        ),
        "kernel_overflow_values": int(
            sum(
                task["kernel"]["exception_counts"]["overflow_values"]
                for task in merged_tasks
            )
        ),
        "kernel_underflow_values": int(
            sum(
                task["kernel"]["exception_counts"]["underflow_values"]
                for task in merged_tasks
            )
        ),
    }

    results = {
        "metadata": {
            "format_version": "1.0",
            "pipeline": "deterministic_generate_model_solve_assess",
            "generator_config": dataset["metadata"]["config"],
            "cost_model": model,
            "anomaly_baseline": {
                "method": anomaly_report["method"],
                "z_threshold": anomaly_report["z_threshold"],
                "baselines": anomaly_report["baselines"],
            },
            "kernel_policy": {
                "matrix_storage_dtype": "float16",
                "accumulator_dtype": "float64",
                "blocked_forward_back_substitution": True,
                "inverse_materialized": False,
                "initial_scale": float(initial_scale),
                "min_scale": float(min_scale),
                "max_scale": float(max_scale),
                "growth_interval": int(growth_interval),
                "block_size": int(block_size),
            },
            "numpy_version": np.__version__,
        },
        "summary": summary,
        "scheduling": schedule,
        "tasks": merged_tasks,
    }

    if output_dir is not None:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        write_dataset(dataset, target / "tasks.json")
        _write_json(results, target / "results.json")
        save_results(results, target / "trajectories.sqlite3")
    return results
