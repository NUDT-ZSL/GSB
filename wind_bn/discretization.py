from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .common import mutual_information_bits


def _state_labels(count: int) -> list[str]:
    presets = {
        1: ["恒定"],
        2: ["低", "高"],
        3: ["低", "中", "高"],
        4: ["低", "中低", "中高", "高"],
        5: ["低", "较低", "中", "较高", "高"],
    }
    return presets.get(count, [f"分箱{index + 1}" for index in range(count)])


@dataclass
class FeatureDiscretizer:
    feature_name: str
    edges: list[float]
    effective_bins: int
    state_labels: list[str]
    missing_code: int | None
    method: str
    requested_bins: int

    def encode_training(self, values: np.ndarray) -> np.ndarray:
        encoded = np.full(values.shape, self.missing_code if self.missing_code is not None else -1, dtype=int)
        finite = np.isfinite(values)
        if self.edges:
            encoded[finite] = np.digitize(values[finite], self.edges, right=False)
        else:
            encoded[finite] = 0
        if np.any(~finite) and self.missing_code is None:
            raise ValueError(
                f"{self.feature_name}: training data contains NaN but no missing state was fitted"
            )
        return encoded

    def evidence_code(self, value: float) -> int | None:
        if not np.isfinite(value):
            return None
        if self.edges:
            return int(np.digitize([value], self.edges, right=False)[0])
        return 0

    def describe(self) -> dict[str, Any]:
        intervals: list[dict[str, Any]] = []
        lower = None
        for upper_index, upper in enumerate(self.edges + [None]):
            intervals.append(
                {
                    "bin": upper_index,
                    "state_label": (
                        self.state_labels[upper_index]
                        if upper_index < len(self.state_labels)
                        else "缺失"
                    ),
                    "lower_inclusive": lower,
                    "upper_exclusive": None if upper is None else float(upper),
                    "upper_inclusive_for_last_bin": upper is None,
                }
            )
            lower = None if upper is None else float(upper)
        return {
            "feature": self.feature_name,
            "method": self.method,
            "requested_bins": self.requested_bins,
            "effective_bins": self.effective_bins,
            "internal_edges": [float(value) for value in self.edges],
            "state_labels": list(self.state_labels),
            "missing_state_index": self.missing_code,
            "missing_policy": "missing is an explicit training state but omitted as evidence at inference",
            "intervals": intervals,
        }


def fit_feature_discretizer(
    feature_name: str, values: np.ndarray, binning_config: dict[str, Any]
) -> FeatureDiscretizer:
    method = str(binning_config.get("method", "quantile"))
    requested_bins = max(1, int(binning_config.get("bins", 3)))
    min_bin_size = max(1, int(binning_config.get("min_bin_size", 1)))
    finite_values = values[np.isfinite(values)]
    if finite_values.size == 0:
        edges: list[float] = []
    elif np.unique(finite_values).size <= 1:
        edges = []
    elif method == "equal_width":
        low = float(np.min(finite_values))
        high = float(np.max(finite_values))
        edges = list(np.linspace(low, high, requested_bins + 1)[1:-1].astype(float))
    else:
        quantiles = np.linspace(0.0, 1.0, requested_bins + 1)[1:-1]
        candidate_edges = np.nanquantile(finite_values, quantiles)
        kept: list[float] = []
        for edge in candidate_edges:
            if not np.isfinite(edge):
                continue
            if kept and abs(float(edge) - kept[-1]) <= 1.0e-12:
                continue
            lower = -np.inf if not kept else kept[-1]
            left_count = int(np.sum((finite_values > lower) & (finite_values <= float(edge))))
            right_count = int(np.sum(finite_values > float(edge)))
            if left_count >= min_bin_size and right_count >= min_bin_size:
                kept.append(float(edge))
        edges = kept

    effective_bins = len(edges) + 1
    missing = bool(np.any(~np.isfinite(values)))
    include_missing = bool(binning_config.get("include_missing_training_bin", True))
    missing_code = effective_bins if missing and include_missing else None
    labels = _state_labels(effective_bins)
    return FeatureDiscretizer(
        feature_name=feature_name,
        edges=[float(edge) for edge in edges],
        effective_bins=effective_bins,
        state_labels=labels,
        missing_code=missing_code,
        method=method,
        requested_bins=requested_bins,
    )


def fit_discretizers(
    feature_names: list[str],
    train_features: np.ndarray,
    binning_config: dict[str, Any],
) -> dict[str, FeatureDiscretizer]:
    return {
        feature_name: fit_feature_discretizer(
            feature_name, train_features[:, column], binning_config
        )
        for column, feature_name in enumerate(feature_names)
    }


def encode_training_matrix(
    feature_names: list[str],
    features: np.ndarray,
    discretizers: dict[str, FeatureDiscretizer],
) -> np.ndarray:
    encoded = np.empty(features.shape, dtype=int)
    for column, feature_name in enumerate(feature_names):
        encoded[:, column] = discretizers[feature_name].encode_training(
            features[:, column]
        )
    return encoded


def evidence_from_row(
    feature_names: list[str],
    row: np.ndarray,
    discretizers: dict[str, FeatureDiscretizer],
) -> dict[str, int]:
    evidence: dict[str, int] = {}
    for column, feature_name in enumerate(feature_names):
        code = discretizers[feature_name].evidence_code(float(row[column]))
        if code is not None:
            evidence[feature_name] = code
    return evidence


def mutual_information_table(
    feature_names: list[str],
    train_encoded: np.ndarray,
    labels: dict[str, np.ndarray],
    discretizers: dict[str, FeatureDiscretizer],
    selection_config: dict[str, Any],
) -> dict[str, Any]:
    threshold = float(selection_config["min_mi_bits"])
    rows: list[dict[str, Any]] = []
    retained: list[str] = []
    removed: list[str] = []
    for column, feature_name in enumerate(feature_names):
        values = train_encoded[:, column]
        mi_by_label = {
            label_name: mutual_information_bits(values, label_values)
            for label_name, label_values in labels.items()
        }
        maximum = max(mi_by_label.values()) if mi_by_label else 0.0
        is_retained = maximum >= threshold
        discretizer = discretizers[feature_name]
        reasons: list[str] = []
        if is_retained:
            retained.append(feature_name)
            reasons.append(
                f"max MI={maximum:.6f} bits >= threshold {threshold:.6f} bits"
            )
        else:
            removed.append(feature_name)
            reasons.append(
                f"max MI={maximum:.6f} bits < threshold {threshold:.6f} bits"
            )
            if discretizer.effective_bins == 1:
                reasons.append("feature is constant after configured perturbation")
        rows.append(
            {
                "feature": feature_name,
                "display_name": None,
                "retained": is_retained,
                "mi_with_damage_bits": float(mi_by_label.get("damage", 0.0)),
                "mi_with_abnormal_vibration_bits": float(
                    mi_by_label.get("abnormal_vibration", 0.0)
                ),
                "selection_mi_bits": float(maximum),
                "threshold_bits": threshold,
                "effective_bins": discretizer.effective_bins,
                "bin_edges": list(discretizer.edges),
                "state_labels": list(discretizer.state_labels),
                "reason": "; ".join(reasons),
                "removal_action": (
                    None
                    if is_retained
                    else "remove node from Bayesian network and drop every incident declared edge"
                ),
            }
        )
    return {
        "criterion": selection_config.get("criterion"),
        "threshold_bits": threshold,
        "retained_features": retained,
        "removed_features": removed,
        "variables": rows,
        "removal_policy": (
            "Variables below threshold are deleted before structure construction. "
            "All declarations touching a deleted node are logged and ignored."
        ),
    }
