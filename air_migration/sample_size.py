from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .config import STRICT
from .models import train_bundle
from .preprocess import align_columns, stratified_subset_indices


BIN_EDGES = (200, 300, 400, 500, 600, 700, 800)
BIN_LABELS = ("100-200", "200-300", "300-400", "400-500", "500-600", "600-700", "700-800", ">800")


def annotation_bin_index(n_samples: int) -> int:
    if n_samples <= BIN_EDGES[0]:
        return 0
    for index, edge in enumerate(BIN_EDGES[1:], start=1):
        if n_samples <= edge:
            return index
    return len(BIN_LABELS) - 1


def strict_constraint_margin(metrics: dict[str, Any]) -> float:
    return min(
        metrics["heavy_recall"] - STRICT["heavy_recall"],
        metrics["macro_f1"] - STRICT["macro_f1"],
        metrics["min_class_recall"] - STRICT["min_class_recall"],
    )


def sparse_constraint_margin(metrics: dict[str, Any]) -> float:
    return min(
        metrics["heavy_recall"] - 0.70,
        metrics["macro_f1"] - 0.65,
    )


def run_learning_curves(
    *,
    station_id: str,
    train_table: Any,
    holdout_table: Any,
    feature_columns: Sequence[str],
    seed: int,
    repeats: int = 3,
    epochs: int = 150,
) -> list[dict[str, Any]]:
    X_train = align_columns(train_table.X, train_table.columns, feature_columns)
    y_train = np.asarray(train_table.y, dtype=int)
    X_holdout = align_columns(holdout_table.X, holdout_table.columns, feature_columns)
    y_holdout = np.asarray(holdout_table.y, dtype=int)

    budgets = [80, 100, 120, 160, 200, 240, 280, 320, 400, 480, 560]
    budgets = [budget for budget in budgets if budget <= len(y_train)]
    if len(y_train) not in budgets:
        budgets.append(len(y_train))
    budgets = sorted(set(budgets))

    rows: list[dict[str, Any]] = []
    for budget in budgets:
        for repeat in range(repeats):
            curve_rng = np.random.default_rng(seed + budget * 101 + repeat * 17)
            indices = stratified_subset_indices(y_train, budget, curve_rng)
            bundle = train_bundle(
                X_train[indices],
                y_train[indices],
                feature_columns,
                seed=seed + budget + repeat,
                epochs=epochs,
                heavy_boost=1.45,
                heavy_threshold=0.38,
                metadata_extra={"station_id": station_id, "sample_budget": budget, "repeat": repeat},
            )
            metrics = bundle.evaluate(X_holdout, y_holdout)
            rows.append(
                {
                    "station_id": station_id,
                    "budget": int(budget),
                    "repeat": int(repeat),
                    "n_train_sampled": int(len(indices)),
                    "heavy_recall": metrics["heavy_recall"],
                    "macro_f1": metrics["macro_f1"],
                    "min_class_recall": metrics["min_class_recall"],
                    "accuracy": metrics["accuracy"],
                    "strict_margin": strict_constraint_margin(metrics),
                    "sparse_margin": sparse_constraint_margin(metrics),
                    "strict_pass": bool(strict_constraint_margin(metrics) >= 0.0),
                    "sparse_pass": bool(sparse_constraint_margin(metrics) >= 0.0),
                }
            )
    return rows


def aggregate_curve(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    aggregates: list[dict[str, Any]] = []
    for budget in sorted({row["budget"] for row in rows}):
        group = [row for row in rows if row["budget"] == budget]
        aggregates.append(
            {
                "budget": int(budget),
                "mean_heavy_recall": float(np.mean([row["heavy_recall"] for row in group])),
                "mean_macro_f1": float(np.mean([row["macro_f1"] for row in group])),
                "mean_min_class_recall": float(np.mean([row["min_class_recall"] for row in group])),
                "mean_strict_margin": float(np.mean([row["strict_margin"] for row in group])),
                "mean_sparse_margin": float(np.mean([row["sparse_margin"] for row in group])),
                "strict_pass_repeat_rate": float(np.mean([row["strict_pass"] for row in group])),
                "sparse_pass_repeat_rate": float(np.mean([row["sparse_pass"] for row in group])),
                "strict_pass": bool(np.mean([row["strict_pass"] for row in group]) >= 0.67),
                "sparse_pass": bool(np.mean([row["sparse_pass"] for row in group]) >= 0.67),
            }
        )
    return aggregates


def _crossing_estimate(budgets: np.ndarray, margins: np.ndarray) -> float:
    order = np.argsort(budgets)
    budgets = budgets[order].astype(float)
    margins = margins[order].astype(float)
    passing = np.flatnonzero(margins >= 0.0)
    if passing.size:
        first = int(passing[0])
        if first == 0:
            return float(max(100.0, budgets[0]))
        x0, x1 = np.log(budgets[first - 1]), np.log(budgets[first])
        y0, y1 = margins[first - 1], margins[first]
        if abs(y1 - y0) < 1e-12:
            return float(budgets[first])
        log_n = x0 + (0.0 - y0) * (x1 - x0) / (y1 - y0)
        return float(np.clip(np.exp(log_n), 100.0, 800.0))
    if len(budgets) >= 2:
        x = np.log(budgets[-min(3, len(budgets)) :])
        y = margins[-min(3, len(margins)) :]
        slope, intercept = np.polyfit(x, y, 1)
        if abs(slope) > 1e-9:
            log_n = -intercept / slope
            return float(np.clip(np.exp(log_n), 100.0, 800.0))
    return float(np.clip(budgets[-1] * 1.5, 100.0, 800.0))


def estimate_required_samples(
    curve_rows: Sequence[dict[str, Any]],
    *,
    bootstrap_iterations: int = 300,
    seed: int = 99173,
    regime: str = "strict",
) -> dict[str, Any]:
    aggregates = aggregate_curve(curve_rows)
    budgets = np.asarray([row["budget"] for row in aggregates], dtype=float)
    margin_key = "mean_strict_margin" if regime == "strict" else "mean_sparse_margin"
    margins = np.asarray([row[margin_key] for row in aggregates], dtype=float)
    point = _crossing_estimate(budgets, margins)

    rng = np.random.default_rng(seed)
    bootstrap_estimates: list[float] = []
    by_budget: dict[int, list[dict[str, Any]]] = {}
    for row in curve_rows:
        by_budget.setdefault(int(row["budget"]), []).append(row)
    for _ in range(bootstrap_iterations):
        boot_margins: list[float] = []
        boot_budgets: list[float] = []
        for budget, group in sorted(by_budget.items()):
            sampled = rng.choice(len(group), size=len(group), replace=True)
            key = "strict_margin" if regime == "strict" else "sparse_margin"
            boot_margins.append(float(np.mean([group[index][key] for index in sampled])))
            boot_budgets.append(float(budget))
        bootstrap_estimates.append(_crossing_estimate(np.asarray(boot_budgets), np.asarray(boot_margins)))
    lower = float(np.percentile(bootstrap_estimates, 2.5))
    upper = float(np.percentile(bootstrap_estimates, 97.5))
    empirical_pass_budget = next((row["budget"] for row in aggregates if row["strict_pass" if regime == "strict" else "sparse_pass"]), None)
    point_bin = annotation_bin_index(int(round(point)))
    reference_budget = empirical_pass_budget if empirical_pass_budget is not None else int(budgets.max())
    reference_bin = annotation_bin_index(reference_budget)
    return {
        "regime": regime,
        "minimum_training_samples_estimate": int(round(point)),
        "confidence_level": 0.95,
        "ci_lower": int(round(max(100.0, lower))),
        "ci_upper": int(round(min(800.0, upper))),
        "bootstrap_iterations": bootstrap_iterations,
        "empirical_pass_budget": empirical_pass_budget,
        "point_bin": BIN_LABELS[point_bin],
        "reference_bin": BIN_LABELS[reference_bin],
        "bin_deviation": abs(point_bin - reference_bin),
        "bin_alignment_ok": abs(point_bin - reference_bin) <= 1,
        "curve_aggregates": aggregates,
    }
