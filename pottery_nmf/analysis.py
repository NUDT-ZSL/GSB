"""Basis interpretation, partition statistics and review-list generation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
from scipy import stats


def _entropy(counts: np.ndarray) -> float:
    values = counts[counts > 0].astype(float)
    total = float(np.sum(values))
    if total <= 0:
        return 0.0
    probabilities = values / total
    return float(-np.sum(probabilities * np.log(probabilities)))


def adjusted_rand_index(labels_a: Sequence[Any], labels_b: Sequence[Any]) -> float:
    """Adjusted Rand index without an external machine-learning dependency."""

    a = np.asarray(list(labels_a), dtype=object)
    b = np.asarray(list(labels_b), dtype=object)
    if a.shape != b.shape:
        raise ValueError("partitions must have the same length")
    n = a.size
    if n == 0:
        return 1.0
    # A compact contingency table constructed without assuming label domains.
    a_values = sorted(set(a.tolist()), key=str)
    b_values = sorted(set(b.tolist()), key=str)
    a_map = {value: index for index, value in enumerate(a_values)}
    b_map = {value: index for index, value in enumerate(b_values)}
    contingency = np.zeros((len(a_values), len(b_values)), dtype=np.int64)
    for value_a, value_b in zip(a, b):
        contingency[a_map[value_a], b_map[value_b]] += 1

    def combinations2(values: np.ndarray) -> int:
        return int(np.sum(values * (values - 1) // 2))

    sum_cells = combinations2(contingency)
    sum_rows = combinations2(contingency.sum(axis=1))
    sum_columns = combinations2(contingency.sum(axis=0))
    total_pairs = n * (n - 1) // 2
    expected = (sum_rows * sum_columns) / total_pairs if total_pairs else 0.0
    maximum = (sum_rows + sum_columns) / 2.0
    denominator = maximum - expected
    if abs(denominator) <= 1.0e-15:
        return 1.0 if np.array_equal(a, b) else 0.0
    return float((sum_cells - expected) / denominator)


def normalized_mutual_info(
    labels_a: Sequence[Any],
    labels_b: Sequence[Any],
    *,
    average_method: str = "arithmetic",
) -> float:
    """Normalised mutual information with deterministic label handling."""

    a = np.asarray(list(labels_a), dtype=object)
    b = np.asarray(list(labels_b), dtype=object)
    if a.shape != b.shape:
        raise ValueError("partitions must have the same length")
    n = a.size
    if n == 0:
        return 1.0
    a_values = sorted(set(a.tolist()), key=str)
    b_values = sorted(set(b.tolist()), key=str)
    a_map = {value: index for index, value in enumerate(a_values)}
    b_map = {value: index for index, value in enumerate(b_values)}
    contingency = np.zeros((len(a_values), len(b_values)), dtype=np.int64)
    for value_a, value_b in zip(a, b):
        contingency[a_map[value_a], b_map[value_b]] += 1
    joint = contingency / n
    row = contingency.sum(axis=1) / n
    column = contingency.sum(axis=0) / n
    mutual_information = 0.0
    for row_index in range(contingency.shape[0]):
        for column_index in range(contingency.shape[1]):
            value = joint[row_index, column_index]
            if value > 0:
                mutual_information += value * math.log(
                    value / (row[row_index] * column[column_index])
                )
    entropy_a = _entropy(contingency.sum(axis=1))
    entropy_b = _entropy(contingency.sum(axis=0))
    if entropy_a <= 0.0 and entropy_b <= 0.0:
        return 1.0
    if average_method == "arithmetic":
        normalizer = (entropy_a + entropy_b) / 2.0
    elif average_method == "geometric":
        normalizer = math.sqrt(entropy_a * entropy_b)
    elif average_method == "min":
        normalizer = min(entropy_a, entropy_b)
    elif average_method == "max":
        normalizer = max(entropy_a, entropy_b)
    else:
        raise ValueError(f"unsupported average_method: {average_method}")
    if normalizer <= 0.0:
        return 0.0
    return float(mutual_information / normalizer)


def build_component_rankings(
    basis: np.ndarray,
    feature_names: Sequence[str],
    *,
    top_n: int = 6,
) -> dict[str, Any]:
    """Rank each basis row by absolute loading and report concentration."""

    matrix = np.asarray(basis, dtype=float)
    if matrix.ndim != 2:
        raise ValueError("basis matrix must be two-dimensional")
    if matrix.shape[1] != len(feature_names):
        raise ValueError("basis feature count does not match feature names")
    components: list[dict[str, Any]] = []
    for component_index in range(matrix.shape[0]):
        row = matrix[component_index]
        absolute = np.abs(row)
        total = float(np.sum(absolute))
        if total > 0:
            shares = absolute / total
            weighted = float(np.sum(shares * shares))
        else:
            shares = np.zeros_like(absolute)
            weighted = 0.0
        feature_count = len(feature_names)
        normalized_hhi = (
            (weighted - 1.0 / feature_count) / (1.0 - 1.0 / feature_count)
            if feature_count > 1
            else 1.0
        )
        raw_entropy = _entropy(absolute)
        entropy_ratio = (
            raw_entropy / math.log(feature_count) if feature_count > 1 else 1.0
        )
        order = sorted(
            range(feature_count),
            key=lambda index: (-float(absolute[index]), index),
        )
        ranked = [
            {
                "feature_index": index,
                "feature": str(feature_names[index]),
                "source": (
                    "morphology"
                    if str(feature_names[index]).startswith("shape_")
                    else "cooccurrence"
                    if str(feature_names[index]).startswith("strata_")
                    else "unknown"
                ),
                "loading": float(row[index]),
                "absolute_loading": float(absolute[index]),
                "absolute_share": float(shares[index]),
            }
            for index in order
        ]
        top_features = ranked[:top_n]
        morphology_ranked = [
            item for item in ranked if item["source"] == "morphology"
        ]
        top_morphology = morphology_ranked[: min(top_n, len(morphology_ranked))]
        top1_share = float(shares[order[0]]) if feature_count else 0.0
        top3_share = float(np.sum(shares[order[:3]])) if feature_count else 0.0
        if normalized_hhi >= 0.50 or top1_share >= 0.50:
            concentration_label = "少数特征主导"
        elif normalized_hhi >= 0.25:
            concentration_label = "中等集中"
        else:
            concentration_label = "多特征均匀混合"
        components.append(
            {
                "component": f"CMP{component_index + 1:02d}",
                "basis_row_index": component_index,
                "loading_sum_absolute": total,
                "top_features": top_features,
                "top_morphology_features": top_morphology,
                "concentration": {
                    "herfindahl_hirschman_index": weighted,
                    "normalized_hhi": float(normalized_hhi),
                    "entropy": raw_entropy,
                    "normalized_entropy": float(entropy_ratio),
                    "effective_feature_count": (
                        float(math.exp(raw_entropy)) if total > 0 else 0.0
                    ),
                    "top1_absolute_share": top1_share,
                    "top3_absolute_share": top3_share,
                    "label": concentration_label,
                },
            }
        )
    return {
        "feature_names": [str(name) for name in feature_names],
        "ranking_rule": (
            "for each basis component, sort joint features by descending absolute loading; "
            "ties keep original column order"
        ),
        "concentration_rule": (
            "normalized HHI >= 0.50 or top-1 absolute share >= 0.50 indicates "
            "few-feature dominance; 0.25 <= normalized HHI < 0.50 indicates medium concentration"
        ),
        "components": components,
    }


def group_morphology_summary(
    artifact_ids: Sequence[str],
    cluster_ids: Sequence[str],
    clusters: Sequence[str] | np.ndarray,
    morphology: np.ndarray,
    feature_names: Sequence[str],
    *,
    per_group_top_n: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return group profiles and globally ranked ANOVA feature differences."""

    matrix = np.asarray(morphology, dtype=float)
    labels = np.asarray(list(clusters), dtype=object)
    ids = list(artifact_ids)
    if matrix.shape[0] != len(ids) or labels.size != len(ids):
        raise ValueError("morphology rows, artifact IDs and cluster labels must align")
    global_mean = np.mean(matrix, axis=0)
    global_std = np.std(matrix, axis=0, ddof=0)

    discrimination: list[dict[str, Any]] = []
    for feature_index, feature in enumerate(feature_names):
        grouped = [
            matrix[labels == cluster_id, feature_index]
            for cluster_id in cluster_ids
            if np.any(labels == cluster_id)
        ]
        if len(grouped) >= 2:
            between = 0.0
            within = 0.0
            total_count = 0
            overall = float(np.mean(np.concatenate(grouped)))
            for values in grouped:
                count = values.size
                total_count += count
                mean = float(np.mean(values))
                between += count * (mean - overall) ** 2
                within += float(np.sum((values - mean) ** 2))
            df_between = len(grouped) - 1
            df_within = total_count - len(grouped)
            if within <= 1.0e-15:
                f_statistic = (
                    1.0e300 if between > 1.0e-15 else 0.0
                )
                p_value = 0.0 if between > 1.0e-15 else 1.0
            else:
                f_statistic = float(
                    (between / df_between) / (within / df_within)
                )
                p_value = float(
                    stats.f.sf(f_statistic, df_between, df_within)
                )
            eta_squared = (
                float(between / (between + within))
                if between + within > 0
                else 0.0
            )
        else:
            f_statistic = 0.0
            p_value = 1.0
            eta_squared = 0.0
        discrimination.append(
            {
                "feature": str(feature),
                "feature_index": feature_index,
                "f_statistic": f_statistic,
                "p_value": p_value,
                "eta_squared": eta_squared,
                "global_mean": float(global_mean[feature_index]),
                "global_std": float(global_std[feature_index]),
            }
        )
    discrimination.sort(
        key=lambda item: (
            -item["f_statistic"],
            item["feature_index"],
        )
    )
    for rank, item in enumerate(discrimination, start=1):
        item["rank"] = rank

    groups: list[dict[str, Any]] = []
    for cluster_id in cluster_ids:
        members = np.flatnonzero(labels == cluster_id)
        if members.size == 0:
            continue
        values = matrix[members]
        means = np.mean(values, axis=0)
        standard_deviations = np.std(values, axis=0, ddof=0)
        group_effects: list[dict[str, Any]] = []
        for feature_index, feature in enumerate(feature_names):
            rest = np.delete(matrix[:, feature_index], members)
            rest_mean = float(np.mean(rest)) if rest.size else float(global_mean[feature_index])
            scale = (
                float(global_std[feature_index])
                if global_std[feature_index] > 1.0e-15
                else 1.0
            )
            effect = float((means[feature_index] - rest_mean) / scale)
            group_effects.append(
                {
                    "feature": str(feature),
                    "feature_index": feature_index,
                    "group_mean": float(means[feature_index]),
                    "other_groups_mean": rest_mean,
                    "standardized_difference": effect,
                }
            )
        group_effects.sort(
            key=lambda item: (-abs(item["standardized_difference"]), item["feature_index"])
        )
        groups.append(
            {
                "cluster_id": str(cluster_id),
                "artifact_count": int(members.size),
                "artifact_ids": [ids[index] for index in members],
                "feature_means": {
                    str(feature): float(means[feature_index])
                    for feature_index, feature in enumerate(feature_names)
                },
                "feature_standard_deviations": {
                    str(feature): float(standard_deviations[feature_index])
                    for feature_index, feature in enumerate(feature_names)
                },
                "top_distinguishing_features": group_effects[:per_group_top_n],
            }
        )
    return groups, discrimination


def _confusion_table(
    predicted: Sequence[Any],
    actual: Sequence[Any],
    row_labels: Sequence[Any],
    column_labels: Sequence[Any],
) -> dict[str, Any]:
    rows = [str(value) for value in row_labels]
    columns = [str(value) for value in column_labels]
    row_map = {value: index for index, value in enumerate(rows)}
    column_map = {value: index for index, value in enumerate(columns)}
    counts = np.zeros((len(rows), len(columns)), dtype=int)
    for left, right in zip(predicted, actual):
        counts[row_map[str(left)], column_map[str(right)]] += 1
    return {
        "row_labels": rows,
        "column_labels": columns,
        "counts": counts.tolist(),
        "row_totals": counts.sum(axis=1).astype(int).tolist(),
        "column_totals": counts.sum(axis=0).astype(int).tolist(),
    }


def _majority_mapping(
    cluster_ids: Sequence[str],
    clusters: np.ndarray,
    labels: Sequence[str],
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    sorted_label_values = sorted(set(str(value) for value in labels))
    for cluster_id in cluster_ids:
        member_labels = np.asarray(
            [str(label) for label, cluster in zip(labels, clusters) if str(cluster) == str(cluster_id)]
        )
        if member_labels.size == 0:
            continue
        selected = sorted_label_values[0]
        selected_count = -1
        for label_value in sorted_label_values:
            count = int(np.sum(member_labels == label_value))
            if count > selected_count:
                selected = label_value
                selected_count = count
        mapping[str(cluster_id)] = selected
    return mapping


def _partition_metrics(labels_a: Sequence[Any], labels_b: Sequence[Any]) -> dict[str, Any]:
    return {
        "artifact_count": int(len(labels_a)),
        "adjusted_rand_index": adjusted_rand_index(labels_a, labels_b),
        "normalized_mutual_info": normalized_mutual_info(labels_a, labels_b),
    }


def coefficient_confidences(coefficients: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return max component share and dominant component index per artifact."""

    matrix = np.asarray(coefficients, dtype=float)
    if matrix.ndim != 2 or matrix.shape[1] == 0:
        raise ValueError("coefficient matrix must have at least one component")
    totals = np.sum(matrix, axis=1, keepdims=True)
    shares = matrix / np.maximum(totals, 1.0e-15)
    dominant = np.argmax(shares, axis=1)
    confidence = shares[np.arange(matrix.shape[0]), dominant]
    return confidence, dominant


@dataclass
class CrossComparison:
    metrics: dict[str, Any]
    confusion_cluster_manual: dict[str, Any]
    confusion_cluster_layer: dict[str, Any]
    confusion_manual_layer: dict[str, Any]
    confusion_cluster_known_group: dict[str, Any] | None
    cluster_to_manual_type: dict[str, str]
    cluster_to_layer: dict[str, str]
    review_rows: list[dict[str, Any]]
    review_summary: dict[str, Any]
    coefficient_confidence: np.ndarray
    dominant_component: np.ndarray


def cross_compare(
    artifact_ids: Sequence[str],
    clusters: Sequence[str] | np.ndarray,
    cluster_ids: Sequence[str],
    manual_types: Sequence[str],
    layers: Sequence[str],
    coefficients: np.ndarray,
    *,
    confidence_threshold: float = 0.50,
    known_groups: Sequence[str] | None = None,
) -> CrossComparison:
    """Compare cluster grouping with manual types and stratigraphic labels."""

    ids = [str(value) for value in artifact_ids]
    cluster_array = np.asarray([str(value) for value in clusters], dtype=object)
    manual_array = np.asarray([str(value) for value in manual_types], dtype=object)
    layer_array = np.asarray([str(value) for value in layers], dtype=object)
    sorted_cluster_ids = [str(value) for value in cluster_ids]
    manual_values = sorted(set(manual_array.tolist()))
    layer_values = sorted(set(layer_array.tolist()))

    cluster_to_manual = _majority_mapping(
        sorted_cluster_ids, cluster_array, manual_array
    )
    cluster_to_layer = _majority_mapping(
        sorted_cluster_ids, cluster_array, layer_array
    )

    confidence, dominant = coefficient_confidences(coefficients)
    if confidence.size != len(ids):
        raise ValueError("coefficient confidence count does not match artifacts")

    confusion_cluster_manual = _confusion_table(
        cluster_array, manual_array, sorted_cluster_ids, manual_values
    )
    confusion_cluster_layer = _confusion_table(
        cluster_array, layer_array, sorted_cluster_ids, layer_values
    )
    confusion_manual_layer = _confusion_table(
        manual_array, layer_array, manual_values, layer_values
    )

    metrics: dict[str, Any] = {
        "cluster_vs_manual_type": {
            **_partition_metrics(cluster_array, manual_array),
            "cluster_majority_manual_type": dict(sorted(cluster_to_manual.items())),
        },
        "cluster_vs_layer": {
            **_partition_metrics(cluster_array, layer_array),
            "cluster_majority_layer": dict(sorted(cluster_to_layer.items())),
        },
        "manual_type_vs_layer": _partition_metrics(manual_array, layer_array),
    }
    known_array = None
    confusion_cluster_known = None
    if known_groups is not None:
        known_array = np.asarray([str(value) for value in known_groups], dtype=object)
        if known_array.size != len(ids):
            raise ValueError("known group labels must align with artifacts")
        known_values = sorted(set(known_array.tolist()))
        confusion_cluster_known = _confusion_table(
            cluster_array, known_array, sorted_cluster_ids, known_values
        )
        known_map = _majority_mapping(sorted_cluster_ids, cluster_array, known_array)
        metrics["cluster_vs_known_group"] = {
            **_partition_metrics(cluster_array, known_array),
            "cluster_majority_known_group": dict(sorted(known_map.items())),
        }

    review_rows: list[dict[str, Any]] = []
    manual_mismatch_count = 0
    low_confidence_count = 0
    for artifact_index, artifact_id in enumerate(ids):
        cluster_id = str(cluster_array[artifact_index])
        manual_type = str(manual_array[artifact_index])
        layer = str(layer_array[artifact_index])
        majority_manual = cluster_to_manual.get(cluster_id, "")
        majority_layer = cluster_to_layer.get(cluster_id, "")
        manual_mismatch = manual_type != majority_manual
        layer_mismatch = layer != majority_layer
        low_confidence = (
            float(confidence[artifact_index]) < float(confidence_threshold)
        )
        if manual_mismatch:
            manual_mismatch_count += 1
        if low_confidence:
            low_confidence_count += 1
        sources: list[str] = []
        if manual_mismatch:
            sources.append("cluster_majority_manual_type_mismatch")
        if low_confidence:
            sources.append("low_coefficient_confidence")
        if layer_mismatch:
            sources.append("cluster_majority_layer_mismatch")
        if manual_mismatch and low_confidence:
            review_rows.append(
                {
                    "artifact_id": artifact_id,
                    "cluster_id": cluster_id,
                    "cluster_majority_manual_type": majority_manual,
                    "manual_type": manual_type,
                    "cluster_majority_layer": majority_layer,
                    "layer": layer,
                    "coefficient_confidence": float(confidence[artifact_index]),
                    "confidence_threshold": float(confidence_threshold),
                    "dominant_component": f"CMP{int(dominant[artifact_index]) + 1:02d}",
                    "conflict_sources": sources,
                    "manual_type_mismatch": manual_mismatch,
                    "layer_mismatch": layer_mismatch,
                    "low_coefficient_confidence": low_confidence,
                    "known_group": (
                        str(known_array[artifact_index])
                        if known_array is not None
                        else ""
                    ),
                }
            )
    review_rows.sort(key=lambda row: str(row["artifact_id"]))

    review_summary = {
        "confidence_threshold": float(confidence_threshold),
        "confidence_definition": (
            "maximum normalized component share in the NMF coefficient row "
            "W[i] / sum_k W[i,k]"
        ),
        "review_rule": (
            "include an artifact when its cluster majority manual type differs "
            "from the recorded manual type AND its coefficient confidence is "
            "below the configured threshold"
        ),
        "manual_mismatch_count": int(manual_mismatch_count),
        "low_confidence_count": int(low_confidence_count),
        "review_count": int(len(review_rows)),
        "review_artifact_ids": [row["artifact_id"] for row in review_rows],
    }

    return CrossComparison(
        metrics=metrics,
        confusion_cluster_manual=confusion_cluster_manual,
        confusion_cluster_layer=confusion_cluster_layer,
        confusion_manual_layer=confusion_manual_layer,
        confusion_cluster_known_group=confusion_cluster_known,
        cluster_to_manual_type=dict(sorted(cluster_to_manual.items())),
        cluster_to_layer=dict(sorted(cluster_to_layer.items())),
        review_rows=review_rows,
        review_summary=review_summary,
        coefficient_confidence=confidence,
        dominant_component=dominant,
    )
