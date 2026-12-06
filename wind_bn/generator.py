from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .common import stable_hash


@dataclass
class SampleBundle:
    feature_names: list[str]
    label_names: list[str]
    features: np.ndarray
    labels: dict[str, np.ndarray]
    blade_ids: list[str]
    injected_conflict: np.ndarray
    conflict_type: list[str | None]
    split_indices: dict[str, np.ndarray]

    @property
    def n_samples(self) -> int:
        return int(self.features.shape[0])

    def metadata(self) -> dict[str, Any]:
        return {
            "n_samples": self.n_samples,
            "feature_names": self.feature_names,
            "label_names": self.label_names,
            "split_sizes": {
                split: int(indices.size)
                for split, indices in self.split_indices.items()
            },
            "injected_conflict_count": int(np.sum(self.injected_conflict)),
            "bundle_fingerprint": stable_hash(
                {
                    "features": np.where(np.isnan(self.features), None, self.features).tolist(),
                    "labels": {
                        key: value.tolist() for key, value in self.labels.items()
                    },
                    "blade_ids": self.blade_ids,
                    "split_indices": {
                        key: value.tolist()
                        for key, value in self.split_indices.items()
                    },
                }
            ),
        }

    def rows_for_split(self, split: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row_index in self.split_indices[split]:
            record: dict[str, Any] = {
                "blade_id": self.blade_ids[int(row_index)],
                "split": split,
            }
            for column, feature_name in enumerate(self.feature_names):
                value = float(self.features[int(row_index), column])
                record[feature_name] = None if np.isnan(value) else value
            for label_name in self.label_names:
                record[label_name] = int(self.labels[label_name][int(row_index)])
            record["injected_conflict"] = bool(self.injected_conflict[int(row_index)])
            record["conflict_type"] = self.conflict_type[int(row_index)]
            rows.append(record)
        return rows


def _sigmoid(value: np.ndarray) -> np.ndarray:
    clipped = np.clip(value, -40.0, 40.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def _build_logit(
    feature_names: list[str],
    z_scores: dict[str, np.ndarray],
    specification: dict[str, Any],
) -> np.ndarray:
    intercept = float(specification.get("intercept", 0.0))
    logit = np.full(z_scores[feature_names[0]].shape, intercept, dtype=float)
    for feature_name, coefficient in specification.get("z_coefficients", {}).items():
        logit += float(coefficient) * z_scores[feature_name]
    interaction = specification.get("interaction")
    if interaction:
        logit += float(interaction["coefficient"]) * (
            z_scores[interaction["left"]] * z_scores[interaction["right"]]
        )
    return logit


def _inject_evidence_conflicts(
    features: np.ndarray,
    labels: dict[str, np.ndarray],
    feature_names: list[str],
    test_indices: np.ndarray,
    count: int,
    rng: np.random.Generator,
    blade_ids: list[str],
    injected_conflict: np.ndarray,
    conflict_type: list[str | None],
) -> None:
    if count <= 0 or test_indices.size == 0:
        return
    count = min(count, int(test_indices.size))
    selected = np.sort(rng.choice(test_indices, size=count, replace=False))
    name_to_column = {name: index for index, name in enumerate(feature_names)}
    for ordinal, row_index in enumerate(selected):
        row = features[row_index].copy()
        medians = np.nanmedian(features[test_indices], axis=0)
        row = np.where(np.isnan(row), medians, row)
        if ordinal % 2 == 0:
            conflict_kind = "image_abnormal_spectrum_stable"
            for feature_name in ("texture_contrast", "texture_entropy"):
                column = name_to_column[feature_name]
                row[column] = float(np.nanpercentile(features[test_indices, column], 95.0))
            for feature_name in (
                "spectral_band_1",
                "spectral_band_2",
                "spectral_band_3",
                "spectral_band_4",
            ):
                column = name_to_column[feature_name]
                row[column] = float(np.nanpercentile(features[test_indices, column], 15.0))
            for feature_name in ("rpm_mean", "rpm_std"):
                column = name_to_column[feature_name]
                row[column] = float(np.nanpercentile(features[test_indices, column], 20.0))
            labels["damage"][row_index] = 1
            labels["abnormal_vibration"][row_index] = 0
            conflict_type[row_index] = conflict_kind
        else:
            conflict_kind = "image_normal_spectrum_abnormal"
            for feature_name in ("texture_contrast", "texture_entropy"):
                column = name_to_column[feature_name]
                row[column] = float(np.nanpercentile(features[test_indices, column], 10.0))
            for feature_name in ("spectral_band_1", "spectral_band_2", "spectral_band_3"):
                column = name_to_column[feature_name]
                row[column] = float(np.nanpercentile(features[test_indices, column], 95.0))
            row[name_to_column["spectral_band_4"]] = float(
                np.nanpercentile(features[test_indices, name_to_column["spectral_band_4"]], 35.0)
            )
            for feature_name in ("rpm_mean", "rpm_std"):
                column = name_to_column[feature_name]
                row[column] = float(np.nanpercentile(features[test_indices, column], 90.0))
            labels["damage"][row_index] = 0
            labels["abnormal_vibration"][row_index] = 1
            conflict_type[row_index] = conflict_kind
        features[row_index] = row
        injected_conflict[row_index] = True
        blade_ids[row_index] = f"{blade_ids[row_index]}-CONFLICT"


def generate_samples(config: dict[str, Any]) -> SampleBundle:
    data_config = config["data"]
    generator_config = data_config["generator"]
    seed = int(config["runtime"]["seed"])
    n_samples = int(data_config["n_samples"])
    rng = np.random.default_rng(seed)

    features_config = data_config["features"]
    feature_names = [item["name"] for item in features_config]
    label_config = data_config["labels"]
    label_names = list(label_config.keys())
    feature_parameters = generator_config["feature_parameters"]
    correlations = generator_config.get("feature_correlations", {})

    features = np.zeros((n_samples, len(feature_names)), dtype=float)
    z_scores: dict[str, np.ndarray] = {}
    for column, feature_name in enumerate(feature_names):
        specification = feature_parameters[feature_name]
        noise = rng.normal(0.0, 1.0, size=n_samples)
        value = float(specification["mean"]) + float(specification["sd"]) * noise
        for prior_name, coefficient in correlations.get(feature_name, {}).items():
            prior_column = feature_names.index(prior_name)
            mean = float(feature_parameters[prior_name]["mean"])
            sd = float(feature_parameters[prior_name]["sd"])
            value += float(coefficient) * (features[:, prior_column] - mean)
        features[:, column] = value
        z_scores[feature_name] = (
            features[:, column] - float(specification["mean"])
        ) / float(specification["sd"])

    damage_probability = _sigmoid(
        _build_logit(feature_names, z_scores, generator_config["damage_logit"])
    )
    vibration_probability = _sigmoid(
        _build_logit(
            feature_names, z_scores, generator_config["abnormal_vibration_logit"]
        )
    )
    labels = {
        "damage": (rng.random(n_samples) < damage_probability).astype(int),
        "abnormal_vibration": (
            rng.random(n_samples) < vibration_probability
        ).astype(int),
    }

    constant_features = data_config.get("perturbations", {}).get(
        "constant_features", {}
    )
    for feature_name, value in constant_features.items():
        features[:, feature_names.index(feature_name)] = float(value)

    blade_prefix = str(data_config.get("blade_id_prefix", "BLD"))
    blade_ids = [f"{blade_prefix}-{index + 1:04d}" for index in range(n_samples)]
    injected_conflict = np.zeros(n_samples, dtype=bool)
    conflict_type: list[str | None] = [None] * n_samples

    split_specification = data_config["split"]
    permutation = rng.permutation(n_samples)
    n_train = int(round(n_samples * float(split_specification["train"])))
    n_validation = int(round(n_samples * float(split_specification["validation"])))
    n_train = max(1, min(n_train, n_samples - 2))
    n_validation = max(1, min(n_validation, n_samples - n_train - 1))
    split_indices = {
        "train": np.sort(permutation[:n_train]),
        "validation": np.sort(permutation[n_train : n_train + n_validation]),
        "test": np.sort(permutation[n_train + n_validation :]),
    }

    perturbations = data_config.get("perturbations", {})
    missing_rates = perturbations.get("missing_rate_by_split", {})
    for split_name, indices in split_indices.items():
        rate = float(missing_rates.get(split_name, 0.0))
        if rate <= 0.0 or indices.size == 0:
            continue
        split_rng = np.random.default_rng(seed + 7919 + sum(map(ord, split_name)))
        mask = split_rng.random((indices.size, len(feature_names)) ) < rate
        selected = features[np.ix_(indices, np.arange(len(feature_names)))]
        selected[mask] = np.nan
        features[np.ix_(indices, np.arange(len(feature_names)))] = selected

    conflict_count = int(perturbations.get("conflict_test_samples", 0))
    conflict_rng = np.random.default_rng(seed + 104729)
    _inject_evidence_conflicts(
        features=features,
        labels=labels,
        feature_names=feature_names,
        test_indices=split_indices["test"],
        count=conflict_count,
        rng=conflict_rng,
        blade_ids=blade_ids,
        injected_conflict=injected_conflict,
        conflict_type=conflict_type,
    )

    return SampleBundle(
        feature_names=feature_names,
        label_names=label_names,
        features=features,
        labels=labels,
        blade_ids=blade_ids,
        injected_conflict=injected_conflict,
        conflict_type=conflict_type,
        split_indices=split_indices,
    )
