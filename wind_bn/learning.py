from __future__ import annotations

from typing import Any

import numpy as np

from .common import cartesian_product


def node_cardinalities_and_labels(
    nodes: list[str],
    parent_sets: dict[str, list[str]],
    retained_features: list[str],
    target_names: list[str],
    train_encoded: np.ndarray,
    feature_names: list[str],
    labels: dict[str, np.ndarray],
    discretizers: dict[str, Any],
    label_config: dict[str, Any],
) -> tuple[dict[str, int], dict[str, list[str]]]:
    cardinalities: dict[str, int] = {}
    state_labels: dict[str, list[str]] = {}
    for node in nodes:
        if node in retained_features:
            column = feature_names.index(node)
            count = int(np.max(train_encoded[:, column])) + 1
            discretizer = discretizers[node]
            labels_for_node = list(discretizer.state_labels)
            if count > len(labels_for_node):
                labels_for_node.extend(
                    ["缺失"] * (count - len(labels_for_node))
                )
            cardinalities[node] = count
            state_labels[node] = labels_for_node
        elif node in target_names:
            states = list(label_config[node]["states"])
            cardinalities[node] = len(states)
            state_labels[node] = list(label_config[node]["state_names"])
        else:
            raise ValueError(f"Unknown node {node}")
    return cardinalities, state_labels


def _node_values_from_source(
    node: str,
    retained_features: list[str],
    feature_names: list[str],
    train_encoded: np.ndarray,
    labels: dict[str, np.ndarray],
) -> np.ndarray:
    if node in retained_features:
        return train_encoded[:, feature_names.index(node)].astype(int)
    return labels[node].astype(int)


def _parent_combo_label(
    combo: tuple[int, ...],
    parents: list[str],
    state_labels: dict[str, list[str]],
) -> str:
    if not combo:
        return "ROOT"
    return " | ".join(
        f"{parent}={state_labels[parent][index]}"
        for parent, index in zip(parents, combo)
    )


def learn_parameters(
    nodes: list[str],
    parent_sets: dict[str, list[str]],
    retained_features: list[str],
    feature_names: list[str],
    target_names: list[str],
    train_encoded: np.ndarray,
    labels: dict[str, np.ndarray],
    cardinalities: dict[str, int],
    state_labels: dict[str, list[str]],
    learning_config: dict[str, Any],
) -> dict[str, Any]:
    smoothing = float(learning_config.get("smoothing", 1.0))
    sparse_threshold = int(
        learning_config.get("dense_parent_combination_threshold", 5)
    )
    tolerance = float(learning_config.get("convergence_tolerance", 1.0e-12))
    log_all = bool(
        learning_config.get("log_all_parent_combination_corrections", True)
    )
    n_samples = int(train_encoded.shape[0])

    cpt_tables: dict[str, Any] = {}
    node_logs: dict[str, Any] = {}
    for node in nodes:
        parents = list(parent_sets.get(node, []))
        node_values = _node_values_from_source(
            node, retained_features, feature_names, train_encoded, labels
        )
        node_cardinality = cardinalities[node]
        parent_cardinalities = [cardinalities[parent] for parent in parents]
        combinations = cartesian_product(parent_cardinalities)

        counts_by_parent: dict[tuple[int, ...], np.ndarray] = {
            combo: np.zeros(node_cardinality, dtype=float)
            for combo in combinations
        }
        if parents:
            parent_arrays = [
                _node_values_from_source(
                    parent, retained_features, feature_names, train_encoded, labels
                )
                for parent in parents
            ]
            for row_index in range(n_samples):
                combo = tuple(
                    int(parent_array[row_index])
                    for parent_array in parent_arrays
                )
                if combo in counts_by_parent:
                    counts_by_parent[combo][int(node_values[row_index])] += 1.0
        else:
            counts_by_parent[()][:] = np.bincount(
                node_values, minlength=node_cardinality
            ).astype(float)

        global_counts = np.sum(
            np.stack(list(counts_by_parent.values()), axis=0), axis=0
        ) if counts_by_parent else np.zeros(node_cardinality, dtype=float)
        global_total = float(np.sum(global_counts))
        global_mle = (
            global_counts / global_total
            if global_total > 0.0
            else np.full(node_cardinality, 1.0 / node_cardinality)
        )

        entries: list[dict[str, Any]] = []
        corrections: list[dict[str, Any]] = []
        max_delta = 0.0
        delta_sum = 0.0
        corrected_count = 0
        zero_count = 0
        sparse_count = 0
        for combo in combinations:
            counts = counts_by_parent[combo]
            total = float(np.sum(counts))
            if total > 0.0:
                mle = counts / total
            else:
                mle = global_mle.copy()
            if total > 0.0:
                smoothed = (counts + smoothing) / (
                    total + smoothing * node_cardinality
                )
            else:
                smoothed = (global_counts + smoothing) / (
                    global_total + smoothing * node_cardinality
                )
            per_value_delta = np.abs(smoothed - mle)
            combo_delta = float(np.max(per_value_delta))
            max_delta = max(max_delta, combo_delta)
            delta_sum += combo_delta
            corrected = combo_delta > tolerance
            is_zero = total <= 0.0
            is_sparse = 0.0 < total < float(sparse_threshold)
            if corrected:
                corrected_count += 1
            if is_zero:
                zero_count += 1
            if is_sparse:
                sparse_count += 1
            entry = {
                "parent_indices": list(combo),
                "parent_labels": _parent_combo_label(combo, parents, state_labels),
                "counts": [int(value) for value in counts.tolist()],
                "total_count": int(total),
                "mle_probabilities": [float(value) for value in mle.tolist()],
                "smoothed_probabilities": [
                    float(value) for value in smoothed.tolist()
                ],
                "max_abs_probability_delta": float(combo_delta),
                "zero_count": bool(is_zero),
                "sparse_count": bool(is_sparse),
            }
            entries.append(entry)
            if log_all and (corrected or is_zero or is_sparse):
                corrections.append(
                    {
                        "parent_indices": list(combo),
                        "parent_labels": entry["parent_labels"],
                        "total_count": int(total),
                        "mle_probabilities": entry["mle_probabilities"],
                        "smoothed_probabilities": entry["smoothed_probabilities"],
                        "max_abs_probability_delta": float(combo_delta),
                        "zero_count": bool(is_zero),
                        "sparse_count": bool(is_sparse),
                    }
                )

        cpt_tables[node] = {
            "parents": parents,
            "node_cardinality": node_cardinality,
            "state_labels": list(state_labels[node]),
            "parent_cardinalities": parent_cardinalities,
            "entries": entries,
        }
        node_logs[node] = {
            "method": "closed-form maximum likelihood followed by Dirichlet/Laplace smoothing",
            "smoothing_strength": smoothing,
            "convergence_tolerance": tolerance,
            "iterations": [
                {
                    "iteration": 0,
                    "description": "unsmoothed MLE evaluated",
                    "max_abs_probability_delta_to_smoothed": float(max_delta),
                },
                {
                    "iteration": 1,
                    "description": "smoothed CPT fixed point",
                    "max_abs_probability_delta_to_previous": 0.0,
                    "converged": True,
                },
            ],
            "parent_combination_count": len(combinations),
            "corrected_parent_combination_count": corrected_count,
            "zero_count_parent_combination_count": zero_count,
            "sparse_parent_combination_count": sparse_count,
            "mean_abs_probability_delta": (
                delta_sum / len(combinations) if combinations else 0.0
            ),
            "max_abs_probability_delta_before_after_smoothing": float(max_delta),
            "correction_details": corrections,
            "fallback_policy": (
                "unseen parent combinations fall back to smoothed global node prior; "
                "sparse combinations use the configured scalar smoothing strength"
            ),
        }

    return {
        "learning_method": (
            "maximum likelihood estimate with configurable Dirichlet/Laplace "
            "smoothing on the MI-filtered discrete training set"
        ),
        "smoothing_strength": smoothing,
        "sparse_parent_combination_threshold": sparse_threshold,
        "n_training_samples": n_samples,
        "cpt": cpt_tables,
        "node_logs": node_logs,
    }
