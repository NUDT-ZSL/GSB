"""Quantile encoding, restricted interactions, and reverse column mappings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import Settings
from .data import METADATA_FIELDS, NUMERIC_FEATURES, normalize_category
from .reports import write_csv, write_json

CROSS_NUMERIC_FEATURES = (
    "hist_hue_mean",
    "hist_saturation_mean",
    "texture_contrast",
    "texture_correlation",
    "shape_solidity",
    "shape_circularity",
)

CROSS_CATEGORY_PAIRS = (
    ("label_source", "device_type"),
    ("station", "device_type"),
)

DISAGREEMENT_FEATURES = (
    "annotation_agreement_ratio",
    "disagreement_flag",
    "disagreement_tie",
    "disagreement_degree",
    "annotation_count",
)


def _safe_token(value: str) -> str:
    token = re.sub(r"[^0-9A-Za-z_]+", "_", str(value).strip().casefold())
    return token.strip("_") or "other"


@dataclass
class Encoder:
    """A fitted, serializable encoder whose boundaries can be reused after restart."""

    numeric_features: tuple[str, ...] = NUMERIC_FEATURES
    categorical_fields: tuple[str, ...] = METADATA_FIELDS
    numeric_bins: int = 4
    max_category_levels: int = 8
    quantile_values: dict[str, list[float]] = field(default_factory=dict)
    quantile_edges: dict[str, list[float]] = field(default_factory=dict)
    category_levels: dict[str, list[str]] = field(default_factory=dict)
    category_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    cross_numeric_features: tuple[str, ...] = CROSS_NUMERIC_FEATURES
    cross_category_pairs: tuple[tuple[str, str], ...] = CROSS_CATEGORY_PAIRS
    feature_names: list[str] = field(default_factory=list)
    feature_kinds: dict[str, str] = field(default_factory=dict)
    mapping: list[dict[str, Any]] = field(default_factory=list)
    fitted_rows: int = 0
    seed: int = 0

    @classmethod
    def fit(cls, frame: pd.DataFrame, settings: Settings) -> "Encoder":
        encoder = cls(
            numeric_bins=settings.numeric_bins,
            max_category_levels=settings.max_category_levels,
            seed=settings.seed,
            fitted_rows=len(frame),
        )
        numeric_values: dict[str, list[float]] = {}
        for feature in encoder.numeric_features:
            values = pd.to_numeric(frame[feature], errors="coerce").to_numpy(dtype=float)
            if np.isnan(values).any():
                raise ValueError(f"numeric feature {feature} contains missing values")
            array = np.sort(values)
            numeric_values[feature] = array.tolist()
            quantiles = (np.arange(1, encoder.numeric_bins) / encoder.numeric_bins).tolist()
            edges = np.unique(np.quantile(values, quantiles, method="linear")).astype(float)
            encoder.quantile_edges[feature] = [float(value) for value in edges]
        encoder.quantile_values = numeric_values

        for category_field in encoder.categorical_fields:
            normalized = frame[category_field].map(lambda value, field=category_field: normalize_category(field, value))
            counts = normalized.value_counts(sort=False).to_dict()
            ordered = sorted(
                ((str(value), int(count)) for value, count in counts.items()),
                key=lambda item: (-item[1], item[0]),
            )
            kept = [value for value, _ in ordered[: encoder.max_category_levels]]
            if "other" in kept:
                kept = [value for value in kept if value != "other"] + ["other"]
            elif len(kept) < encoder.max_category_levels:
                kept.append("other")
            encoder.category_levels[category_field] = kept
            encoder.category_counts[category_field] = {
                str(value): int(count) for value, count in counts.items()
            }

        encoder._build_schema()
        encoded = encoder.transform(frame)
        if encoded.shape != (len(frame), len(encoder.feature_names)):
            raise ValueError("encoder schema does not match transformed frame")
        return encoder

    def _build_schema(self) -> None:
        self.feature_names = []
        self.feature_kinds = {}
        self.mapping = []

        def add(name: str, kind: str, entry: dict[str, Any]) -> None:
            if name in self.feature_kinds:
                raise ValueError(f"duplicate encoded feature {name}")
            self.feature_names.append(name)
            self.feature_kinds[name] = kind
            entry["encoded_feature"] = name
            entry["kind"] = kind
            self.mapping.append(entry)

        for feature in self.numeric_features:
            add(
                f"q__{feature}",
                "numeric_quantile",
                {
                    "source_fields": feature,
                    "transform": "empirical_quantile_uniform",
                },
            )
            edges = self.quantile_edges[feature]
            for bin_index in range(len(edges) + 1):
                lower = None if bin_index == 0 else edges[bin_index - 1]
                upper = None if bin_index == len(edges) else edges[bin_index]
                add(
                    f"qbin__{feature}__{bin_index}",
                    "numeric_interval",
                    {
                        "source_fields": feature,
                        "transform": "quantile_bin_one_hot",
                        "bin_index": bin_index,
                        "interval_low": lower,
                        "interval_high": upper,
                    },
                )

        for category_field in self.categorical_fields:
            for level in self.category_levels[category_field]:
                add(
                    f"cat__{category_field}__{_safe_token(level)}",
                    "categorical",
                    {
                        "source_fields": category_field,
                        "transform": "normalized_one_hot",
                        "category_field": category_field,
                        "category_value": level,
                    },
                )

        for numeric_feature in self.cross_numeric_features:
            edges = self.quantile_edges[numeric_feature]
            for bin_index in range(len(edges) + 1):
                for category_field in self.categorical_fields:
                    for level in self.category_levels[category_field]:
                        add(
                            f"cross__num__{numeric_feature}__{bin_index}"
                            f"__cat__{category_field}__{_safe_token(level)}",
                            "cross_numeric_category",
                            {
                                "source_fields": f"{numeric_feature}|{category_field}",
                                "transform": "numeric_interval_x_normalized_category",
                                "numeric_field": numeric_feature,
                                "bin_index": bin_index,
                                "category_field": category_field,
                                "category_value": level,
                            },
                        )

        for left_field, right_field in self.cross_category_pairs:
            if left_field not in self.categorical_fields or right_field not in self.categorical_fields:
                continue
            for left_level in self.category_levels[left_field]:
                for right_level in self.category_levels[right_field]:
                    add(
                        f"cross__cat__{left_field}__{_safe_token(left_level)}"
                        f"__{right_field}__{_safe_token(right_level)}",
                        "cross_category_category",
                        {
                            "source_fields": f"{left_field}|{right_field}",
                            "transform": "normalized_category_pair",
                            "left_field": left_field,
                            "left_value": left_level,
                            "right_field": right_field,
                            "right_value": right_level,
                        },
                    )

        for feature in DISAGREEMENT_FEATURES:
            add(
                f"disagree__{feature}",
                "disagreement",
                {
                    "source_fields": "|".join(
                        [column for column in ("annotation_1", "annotation_2", "annotation_3", "disagreement_flag")]
                    ),
                    "transform": "agreement_and_conflict_derivation",
                    "derived_feature": feature,
                },
            )

    def _quantile_score(self, feature: str, values: np.ndarray) -> np.ndarray:
        reference = np.asarray(self.quantile_values[feature], dtype=float)
        left = np.searchsorted(reference, values, side="left")
        right = np.searchsorted(reference, values, side="right")
        rank = (left + right) / 2.0
        return np.clip((rank + 0.5) / max(len(reference), 1), 0.0, 1.0)

    def _bin_index(self, feature: str, values: np.ndarray) -> np.ndarray:
        return np.searchsorted(np.asarray(self.quantile_edges[feature], dtype=float), values, side="right")

    def _normalized_category(self, field: str, value: Any) -> str:
        normalized = normalize_category(field, value)
        levels = self.category_levels[field]
        return normalized if normalized in levels else "other"

    def transform(self, frame: pd.DataFrame) -> pd.DataFrame:
        if not self.feature_names:
            raise ValueError("encoder is not fitted")
        row_count = len(frame)
        output: dict[str, np.ndarray] = {}

        numeric_scores: dict[str, np.ndarray] = {}
        numeric_bins: dict[str, np.ndarray] = {}
        for feature in self.numeric_features:
            values = pd.to_numeric(frame[feature], errors="raise").to_numpy(dtype=float)
            numeric_scores[feature] = self._quantile_score(feature, values)
            numeric_bins[feature] = self._bin_index(feature, values)
            output[f"q__{feature}"] = numeric_scores[feature]
            edges = self.quantile_edges[feature]
            for bin_index in range(len(edges) + 1):
                output[f"qbin__{feature}__{bin_index}"] = (numeric_bins[feature] == bin_index).astype(float)

        normalized_categories: dict[str, list[str]] = {}
        for category_field in self.categorical_fields:
            normalized = [
                self._normalized_category(category_field, value)
                for value in frame[category_field].tolist()
            ]
            normalized_categories[category_field] = normalized
            normalized_array = np.asarray(normalized, dtype=object)
            for level in self.category_levels[category_field]:
                output[f"cat__{category_field}__{_safe_token(level)}"] = (
                    normalized_array == level
                ).astype(float)

        for numeric_feature in self.cross_numeric_features:
            for bin_index in range(len(self.quantile_edges[numeric_feature]) + 1):
                bin_active = numeric_bins[numeric_feature] == bin_index
                for category_field in self.categorical_fields:
                    normalized_array = np.asarray(normalized_categories[category_field], dtype=object)
                    for level in self.category_levels[category_field]:
                        output[
                            f"cross__num__{numeric_feature}__{bin_index}"
                            f"__cat__{category_field}__{_safe_token(level)}"
                        ] = (bin_active & (normalized_array == level)).astype(float)

        for left_field, right_field in self.cross_category_pairs:
            left_array = np.asarray(normalized_categories[left_field], dtype=object)
            right_array = np.asarray(normalized_categories[right_field], dtype=object)
            for left_level in self.category_levels[left_field]:
                for right_level in self.category_levels[right_field]:
                    output[
                        f"cross__cat__{left_field}__{_safe_token(left_level)}"
                        f"__{right_field}__{_safe_token(right_level)}"
                    ] = ((left_array == left_level) & (right_array == right_level)).astype(float)

        derived_values = {
            "annotation_agreement_ratio": frame["annotation_agreement_ratio"].to_numpy(dtype=float),
            "disagreement_flag": frame["disagreement_flag"].to_numpy(dtype=float),
            "disagreement_tie": frame["disagreement_tie"].to_numpy(dtype=float),
            "disagreement_degree": frame["disagreement_degree"].to_numpy(dtype=float),
            "annotation_count": frame["annotation_count"].to_numpy(dtype=float),
        }
        for feature, values in derived_values.items():
            output[f"disagree__{feature}"] = values

        matrix = pd.DataFrame(output, index=frame.index)
        matrix = matrix.reindex(columns=self.feature_names, fill_value=0.0)
        if len(matrix) != row_count:
            raise ValueError("encoder transform returned an incorrect number of rows")
        return matrix.astype(np.float64)

    def mapping_frame(self) -> pd.DataFrame:
        rows: list[dict[str, Any]] = []
        for entry in self.mapping:
            row = {
                "encoded_feature": entry.get("encoded_feature"),
                "kind": entry.get("kind"),
                "source_fields": entry.get("source_fields"),
                "transform": entry.get("transform"),
                "bin_index": entry.get("bin_index"),
                "interval_low": entry.get("interval_low"),
                "interval_high": entry.get("interval_high"),
                "category_field": entry.get("category_field"),
                "category_value": entry.get("category_value"),
                "numeric_field": entry.get("numeric_field"),
                "left_field": entry.get("left_field"),
                "left_value": entry.get("left_value"),
                "right_field": entry.get("right_field"),
                "right_value": entry.get("right_value"),
                "derived_feature": entry.get("derived_feature"),
            }
            rows.append(row)
        return pd.DataFrame(rows)

    def refresh_quantile_boundaries(self, frame: pd.DataFrame) -> dict[str, Any]:
        """Recompute persisted quantile boundaries from the current valid sample.

        Review-only label changes leave the boundaries numerically unchanged. A
        numeric correction can move them, in which case the caller should
        re-transform all rows to keep the unified matrix coherent.
        """

        changed: list[dict[str, Any]] = []
        for feature in self.numeric_features:
            previous_edges = list(self.quantile_edges[feature])
            values = pd.to_numeric(frame[feature], errors="raise").to_numpy(dtype=float)
            self.quantile_values[feature] = np.sort(values).tolist()
            quantiles = (
                np.arange(1, self.numeric_bins) / self.numeric_bins
            ).tolist()
            edges = np.unique(np.quantile(values, quantiles, method="linear")).astype(float)
            self.quantile_edges[feature] = [float(value) for value in edges]
            if previous_edges != self.quantile_edges[feature]:
                changed.append(
                    {
                        "feature": feature,
                        "previous_edges": previous_edges,
                        "current_edges": self.quantile_edges[feature],
                    }
                )
        self._build_schema()
        return {
            "boundary_feature_count": len(self.numeric_features),
            "changed_boundary_count": len(changed),
            "changed_boundaries": changed,
        }

    def save(self, state_dir: str | Path, reports_dir: str | Path | None = None) -> dict[str, str]:
        state_path = Path(state_dir)
        state_path.mkdir(parents=True, exist_ok=True)
        mapping_path = state_path / "encoding_mapping.csv"
        write_csv(mapping_path, self.mapping_frame())
        metadata = {
            "numeric_features": list(self.numeric_features),
            "categorical_fields": list(self.categorical_fields),
            "numeric_bins": self.numeric_bins,
            "max_category_levels": self.max_category_levels,
            "quantile_edges": self.quantile_edges,
            "category_levels": self.category_levels,
            "category_counts": self.category_counts,
            "cross_numeric_features": list(self.cross_numeric_features),
            "cross_category_pairs": [list(pair) for pair in self.cross_category_pairs],
            "feature_names": self.feature_names,
            "feature_kinds": self.feature_kinds,
            "fitted_rows": self.fitted_rows,
            "seed": self.seed,
            "mapping": self.mapping,
        }
        metadata_path = state_path / "encoder_metadata.json"
        write_json(metadata_path, metadata)
        report_mapping_path = None
        if reports_dir:
            report_dir = Path(reports_dir)
            report_mapping_path = write_csv(report_dir / "encoding_mapping.csv", self.mapping_frame())
            write_json(
                report_dir / "encoding_mapping.json",
                {
                    "row_count": len(self.mapping),
                    "feature_count": len(self.feature_names),
                    "source_to_encoded": self.mapping,
                },
            )
        return {
            "mapping_csv": str(mapping_path),
            "metadata_json": str(metadata_path),
            "report_mapping_csv": str(report_mapping_path) if report_mapping_path else "",
        }

    @classmethod
    def from_metadata(cls, payload: dict[str, Any]) -> "Encoder":
        return cls(
            numeric_features=tuple(payload["numeric_features"]),
            categorical_fields=tuple(payload["categorical_fields"]),
            numeric_bins=int(payload["numeric_bins"]),
            max_category_levels=int(payload["max_category_levels"]),
            quantile_values={},
            quantile_edges={key: list(value) for key, value in payload["quantile_edges"].items()},
            category_levels={key: list(value) for key, value in payload["category_levels"].items()},
            category_counts={key: dict(value) for key, value in payload["category_counts"].items()},
            cross_numeric_features=tuple(payload["cross_numeric_features"]),
            cross_category_pairs=tuple(tuple(pair) for pair in payload["cross_category_pairs"]),
            feature_names=list(payload["feature_names"]),
            feature_kinds=dict(payload["feature_kinds"]),
            mapping=list(payload["mapping"]),
            fitted_rows=int(payload["fitted_rows"]),
            seed=int(payload["seed"]),
        )


def write_encoder_metadata(path: str | Path, encoder: Encoder, extra: dict[str, Any] | None = None) -> Path:
    payload = {
        "numeric_features": list(encoder.numeric_features),
        "categorical_fields": list(encoder.categorical_fields),
        "quantile_edges": encoder.quantile_edges,
        "category_levels": encoder.category_levels,
        "feature_names": encoder.feature_names,
        "mapping": encoder.mapping,
    }
    if extra:
        payload.update(extra)
    return write_json(path, payload)

