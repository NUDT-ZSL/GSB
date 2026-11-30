from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


DEFAULT_ACTION_COL = "action_label"
DEFAULT_QUALITY_COL = "quality_label"
DEFAULT_GROUP_COL = "athlete_id"
ID_COLUMNS = {"record_id", "athlete_id", "subject_id", "player_id"}
LABEL_COLUMNS = {
    "action_label",
    "quality_label",
    "action",
    "quality",
    "label",
    "target",
}
EXCLUDED_NUMERIC_PATTERNS = (
    r"(^|_)id$",
    r"^id($|_)",
    r"label",
    r"target",
    r"quality",
    r"split",
    r"anomaly",
    r"injected",
    r"original",
    r"timestamp",
    r"time$",
    r"date",
)


def resolve_column(frame: pd.DataFrame, requested: str | None, candidates: list[str]) -> str | None:
    if requested:
        if requested in frame.columns:
            return requested
        matches = [column for column in frame.columns if column.casefold() == requested.casefold()]
        if matches:
            return matches[0]
        raise ValueError(f"数据中找不到列 {requested!r}")
    for candidate in candidates:
        if candidate in frame.columns:
            return candidate
    return None


def read_table(path: str | Path, separator: str | None = None) -> pd.DataFrame:
    path = Path(path)
    suffix = path.suffix.casefold()
    if suffix in {".tsv", ".tab"}:
        frame = pd.read_csv(path, sep=separator or "\t", low_memory=False)
    elif suffix in {".parquet", ".pq"}:
        frame = pd.read_parquet(path)
    else:
        frame = pd.read_csv(path, sep=separator or ",", low_memory=False)
    if frame.empty:
        raise ValueError(f"输入数据为空: {path}")
    return frame


def _looks_like_numeric_feature(column: str) -> bool:
    normalized = column.strip().casefold()
    if normalized in ID_COLUMNS or normalized in LABEL_COLUMNS:
        return False
    return not any(re.search(pattern, normalized) for pattern in EXCLUDED_NUMERIC_PATTERNS)


def infer_numeric_features(
    frame: pd.DataFrame,
    excluded: set[str],
    requested: list[str] | None,
) -> list[str]:
    if requested:
        missing = [column for column in requested if column not in frame.columns]
        if missing:
            raise ValueError(f"指定的数值特征不存在: {missing}")
        return list(dict.fromkeys(requested))
    numeric: list[str] = []
    for column in frame.columns:
        if column in excluded or not _looks_like_numeric_feature(column):
            continue
        converted = pd.to_numeric(frame[column], errors="coerce")
        numeric_ratio = float(converted.notna().mean())
        if numeric_ratio >= 0.5 or pd.api.types.is_numeric_dtype(frame[column]):
            numeric.append(column)
    return numeric


def infer_categorical_features(
    frame: pd.DataFrame,
    excluded: set[str],
    requested: list[str] | None,
    max_cardinality_ratio: float = 0.5,
) -> list[str]:
    if requested:
        missing = [column for column in requested if column not in frame.columns]
        if missing:
            raise ValueError(f"指定的类别特征不存在: {missing}")
        return list(dict.fromkeys(requested))
    categories: list[str] = []
    n_rows = len(frame)
    for column in frame.columns:
        if column in excluded:
            continue
        if pd.api.types.is_object_dtype(frame[column]) or pd.api.types.is_string_dtype(frame[column]):
            unique_count = int(frame[column].nunique(dropna=False))
            if unique_count <= 1:
                continue
            if unique_count / max(n_rows, 1) > max_cardinality_ratio:
                continue
            categories.append(column)
    return categories


@dataclass
class _CategoryEncoder:
    column: str
    levels: list[str]
    rare_level: str | None
    feature_names: list[str]
    kind: str


@dataclass
class FeatureState:
    numeric_features: list[str]
    categorical_features: list[str]
    medians: dict[str, float]
    lower_bounds: dict[str, float]
    upper_bounds: dict[str, float]
    derived_specs: list[dict[str, str]]
    encoders: list[_CategoryEncoder]
    feature_metadata: list[dict[str, Any]]
    audit: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def _detect_left_right_pairs(numeric_features: list[str]) -> list[tuple[str, str, str]]:
    pairs: list[tuple[str, str, str]] = []
    left_by_suffix: dict[str, str] = {}
    right_by_suffix: dict[str, str] = {}
    for feature in numeric_features:
        normalized = feature.casefold()
        if normalized.startswith("left_"):
            left_by_suffix[feature[5:]] = feature
        elif normalized.startswith("l_"):
            left_by_suffix[feature[2:]] = feature
        elif feature.startswith("左_"):
            left_by_suffix[feature[2:]] = feature
        elif feature.startswith("左"):
            left_by_suffix[feature[1:].lstrip("_-")] = feature
        elif normalized.startswith("right_"):
            right_by_suffix[feature[6:]] = feature
        elif normalized.startswith("r_"):
            right_by_suffix[feature[2:]] = feature
        elif feature.startswith("右_"):
            right_by_suffix[feature[2:]] = feature
        elif feature.startswith("右"):
            right_by_suffix[feature[1:].lstrip("_-")] = feature
    for suffix in sorted(set(left_by_suffix) & set(right_by_suffix)):
        pairs.append((left_by_suffix[suffix], right_by_suffix[suffix], suffix))
    return pairs


def _clean_numeric_series(
    series: pd.Series,
    median: float,
    lower: float,
    upper: float,
) -> tuple[np.ndarray, dict[str, int]]:
    converted = pd.to_numeric(series, errors="coerce")
    values = converted.to_numpy(dtype=float, na_value=np.nan)
    non_finite = int((~np.isfinite(values)).sum())
    missing_before = int(pd.isna(converted).sum())
    clipped = int(((values < lower) | (values > upper)).sum())
    values = np.where(np.isfinite(values), values, median)
    values = np.clip(values, lower, upper)
    return values, {
        "missing": missing_before,
        "non_finite": non_finite,
        "clipped": clipped,
    }


def _category_levels(
    values: pd.Series,
    rare_min_count: int,
    rare_min_frequency: float,
    max_levels: int,
) -> tuple[list[str], str | None]:
    normalized = values.fillna("__MISSING__").astype(str)
    counts = normalized.value_counts(dropna=False)
    n_rows = max(len(normalized), 1)
    eligible: list[str] = []
    for level, count in counts.items():
        level = str(level)
        if level == "__RARE__":
            continue
        if count < rare_min_count or count / n_rows < rare_min_frequency:
            continue
        eligible.append(level)
    eligible = sorted(eligible, key=lambda item: (-int(counts[item]), item))[:max_levels]
    eligible = sorted(eligible)
    has_rare = len(eligible) < len([level for level in counts.index if str(level) != "__RARE__"])
    rare_level = "__RARE__" if has_rare else None
    levels = eligible + ([rare_level] if rare_level else [])
    return levels, rare_level


def _encode_level(value: Any, levels: list[str], rare_level: str | None) -> str:
    level = "__MISSING__" if pd.isna(value) else str(value)
    if level in levels:
        return level
    if rare_level:
        return rare_level
    return "__UNKNOWN__"


def _choose_cross_pairs(
    categorical_features: list[str],
    max_pairs: int,
    max_cardinality: int,
    train: pd.DataFrame,
    rare_min_count: int,
    rare_min_frequency: float,
    max_levels: int,
) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
    candidates: list[tuple[int, str, str, int]] = []
    skipped: list[dict[str, Any]] = []
    for left_index, left in enumerate(categorical_features):
        for right in categorical_features[left_index + 1 :]:
            combined = (
                train[left].fillna("__MISSING__").astype(str)
                + "|"
                + train[right].fillna("__MISSING__").astype(str)
            )
            combined_levels, _ = _category_levels(
                combined, rare_min_count, rare_min_frequency, max_levels
            )
            cardinality = len(combined_levels)
            if cardinality > max_cardinality:
                skipped.append(
                    {
                        "pair": [left, right],
                        "reason": "cross_cardinality_limit",
                        "cardinality_after_rare_collapse": cardinality,
                        "max_cross_cardinality": max_cardinality,
                    }
                )
                continue
            semantic_priority = 0
            joined = f"{left} {right}".casefold()
            if "subtype" in joined or "子类" in joined:
                semantic_priority -= 2
            if "venue" in joined or "surface" in joined or "场地" in joined:
                semantic_priority -= 1
            candidates.append((semantic_priority, left, right, cardinality))
    candidates.sort(key=lambda item: (item[0], item[3], item[1], item[2]))
    return [(left, right) for _, left, right, _ in candidates[:max_pairs]], skipped


def fit_feature_state(
    train: pd.DataFrame,
    numeric_features: list[str],
    categorical_features: list[str],
    config: dict[str, Any],
) -> FeatureState:
    if not numeric_features and not categorical_features:
        raise ValueError("没有可用的数值或类别特征")

    lower_quantile = float(config.get("winsor_lower_quantile", 0.005))
    upper_quantile = float(config.get("winsor_upper_quantile", 0.995))
    if not (0.0 <= lower_quantile < upper_quantile <= 1.0):
        raise ValueError("winsor 分位数必须满足 0 <= lower < upper <= 1")

    medians: dict[str, float] = {}
    lower_bounds: dict[str, float] = {}
    upper_bounds: dict[str, float] = {}
    numeric_audit: dict[str, dict[str, int | float]] = {}
    for column in numeric_features:
        converted = pd.to_numeric(train[column], errors="coerce").replace([np.inf, -np.inf], np.nan)
        finite = converted.dropna()
        if finite.empty:
            median = 0.0
            lower = 0.0
            upper = 0.0
        else:
            median = float(finite.median())
            lower = float(finite.quantile(lower_quantile))
            upper = float(finite.quantile(upper_quantile))
            if lower == upper:
                lower = upper = median
        medians[column] = median
        lower_bounds[column] = lower
        upper_bounds[column] = upper
        numeric_audit[column] = {
            "train_missing": int(converted.isna().sum()),
            "train_non_finite": int((~np.isfinite(pd.to_numeric(train[column], errors="coerce").to_numpy(dtype=float, na_value=np.nan))).sum()),
            "median": median,
            "winsor_lower": lower,
            "winsor_upper": upper,
        }

    derived_specs: list[dict[str, str]] = []
    for left, right, suffix in _detect_left_right_pairs(numeric_features):
        derived_specs.append(
            {
                "left": left,
                "right": right,
                "suffix": suffix,
                "symmetry_name": f"sym_{suffix}_symmetry",
                "imbalance_name": f"sym_{suffix}_imbalance",
                "formula_symmetry": f"1 - abs({left}-{right})/(abs({left})+abs({right})+1e-9)",
                "formula_imbalance": f"({left}-{right})/(abs({left})+abs({right})+1e-9)",
            }
        )

    rare_min_count = int(config.get("rare_min_count", 5))
    rare_min_frequency = float(config.get("rare_min_frequency", 0.02))
    max_levels = int(config.get("max_category_levels", 12))
    max_cross_pairs = int(config.get("max_cross_pairs", 2))
    max_cross_cardinality = int(config.get("max_cross_cardinality", 24))

    encoders: list[_CategoryEncoder] = []
    for column in categorical_features:
        levels, rare_level = _category_levels(
            train[column], rare_min_count, rare_min_frequency, max_levels
        )
        encoded = levels[1:] if len(levels) > 1 else []
        if not encoded:
            continue
        encoders.append(
            _CategoryEncoder(
                column=column,
                levels=levels,
                rare_level=rare_level,
                feature_names=[f"{column}__{level}" for level in encoded],
                kind="categorical_onehot",
            )
        )

    cross_pairs, skipped_crosses = _choose_cross_pairs(
        categorical_features,
        max_cross_pairs,
        max_cross_cardinality,
        train,
        rare_min_count,
        rare_min_frequency,
        max_levels,
    )
    for left, right in cross_pairs:
        combined = (
            train[left].fillna("__MISSING__").astype(str)
            + "|"
            + train[right].fillna("__MISSING__").astype(str)
        )
        levels, rare_level = _category_levels(
            combined, rare_min_count, rare_min_frequency, max_levels
        )
        encoded = levels[1:] if len(levels) > 1 else []
        if not encoded:
            continue
        encoders.append(
            _CategoryEncoder(
                column=f"{left}__x__{right}",
                levels=levels,
                rare_level=rare_level,
                feature_names=[f"{left}__x__{right}__{level}" for level in encoded],
                kind="cross_onehot",
            )
        )

    metadata: list[dict[str, Any]] = []
    for column in numeric_features:
        metadata.append(
            {
                "feature": column,
                "source_type": "numeric",
                "source_columns": [column],
                "transformation": "invalid_to_nan -> median_impute -> winsor_clip",
                "median": medians[column],
                "winsor_lower": lower_bounds[column],
                "winsor_upper": upper_bounds[column],
            }
        )
    for spec in derived_specs:
        metadata.append(
            {
                "feature": spec["symmetry_name"],
                "source_type": "derived_symmetry",
                "source_columns": [spec["left"], spec["right"]],
                "transformation": spec["formula_symmetry"],
            }
        )
        metadata.append(
            {
                "feature": spec["imbalance_name"],
                "source_type": "derived_imbalance",
                "source_columns": [spec["left"], spec["right"]],
                "transformation": spec["formula_imbalance"],
            }
        )
    for encoder in encoders:
        source_columns = (
            encoder.column.split("__x__")
            if encoder.kind == "cross_onehot"
            else [encoder.column]
        )
        metadata.append(
            {
                "feature": encoder.feature_names[0].rsplit("__", 1)[0] + "__*",
                "source_type": encoder.kind,
                "source_columns": source_columns,
                "transformation": "one_hot_drop_first_sorted_level_keep_rare_and_missing_levels",
                "levels": encoder.levels,
                "encoded_levels": [
                    name[len(encoder.column) + 2 :] for name in encoder.feature_names
                ],
                "feature_names": encoder.feature_names,
            }
        )

    audit = {
        "numeric_features": numeric_features,
        "categorical_features": categorical_features,
        "numeric_cleaning": numeric_audit,
        "left_right_pairs": derived_specs,
        "categorical_encoders": [
            {
                "column": encoder.column,
                "kind": encoder.kind,
                "levels": encoder.levels,
                "rare_level": encoder.rare_level,
                "encoded_feature_names": encoder.feature_names,
            }
            for encoder in encoders
        ],
        "cross_pair_rules": {
            "max_cross_pairs": max_cross_pairs,
            "max_cross_cardinality": max_cross_cardinality,
            "chosen_pairs": [list(pair) for pair in cross_pairs],
            "skipped_pairs": skipped_crosses,
        },
        "rare_rule": {
            "rare_min_count": rare_min_count,
            "rare_min_frequency": rare_min_frequency,
            "max_category_levels": max_levels,
            "unknown_policy": "map to __RARE__ when present; otherwise all dummy columns are zero",
            "drop_first": True,
        },
    }
    return FeatureState(
        numeric_features=numeric_features,
        categorical_features=categorical_features,
        medians=medians,
        lower_bounds=lower_bounds,
        upper_bounds=upper_bounds,
        derived_specs=derived_specs,
        encoders=encoders,
        feature_metadata=metadata,
        audit=audit,
    )


def transform_features(
    frame: pd.DataFrame,
    state: FeatureState,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    data: dict[str, np.ndarray] = {}
    row_audit = {
        "numeric_missing_filled": np.zeros(len(frame), dtype=int),
        "numeric_non_finite_filled": np.zeros(len(frame), dtype=int),
        "numeric_winsor_clipped": np.zeros(len(frame), dtype=int),
        "unknown_category_count": np.zeros(len(frame), dtype=int),
    }

    for column in state.numeric_features:
        values, stats = _clean_numeric_series(
            frame[column],
            state.medians[column],
            state.lower_bounds[column],
            state.upper_bounds[column],
        )
        data[column] = values
        row_audit["numeric_missing_filled"] += stats["missing"]
        row_audit["numeric_non_finite_filled"] += max(0, stats["non_finite"] - stats["missing"])
        row_audit["numeric_winsor_clipped"] += stats["clipped"]

    for spec in state.derived_specs:
        left = data[spec["left"]]
        right = data[spec["right"]]
        denominator = np.abs(left) + np.abs(right) + 1e-9
        data[spec["symmetry_name"]] = 1.0 - np.abs(left - right) / denominator
        data[spec["imbalance_name"]] = (left - right) / denominator

    for encoder in state.encoders:
        if encoder.kind == "cross_onehot":
            left, right = encoder.column.split("__x__")
            raw_values = (
                frame[left].fillna("__MISSING__").astype(str)
                + "|"
                + frame[right].fillna("__MISSING__").astype(str)
            )
        else:
            raw_values = frame[encoder.column]
        encoded = [
            _encode_level(value, encoder.levels, encoder.rare_level) for value in raw_values
        ]
        unknown = sum(level == "__UNKNOWN__" for level in encoded)
        row_audit["unknown_category_count"] += unknown
        encoded_array = np.asarray(encoded, dtype=object)
        for level, feature_name in zip(encoder.levels[1:], encoder.feature_names):
            data[feature_name] = (encoded_array == level).astype(float)

    matrix = pd.DataFrame(data, index=frame.index)
    audit = pd.DataFrame(row_audit, index=frame.index)
    return matrix, audit


def feature_metadata_frame(state: FeatureState, feature_names: list[str]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for feature in feature_names:
        match = next(
            (
                item
                for item in state.feature_metadata
                if feature == item["feature"] or feature in item.get("feature_names", [])
            ),
            None,
        )
        if match:
            row = dict(match)
            row["feature"] = feature
            row.pop("feature_names", None)
            rows.append(row)
        else:
            rows.append(
                {
                    "feature": feature,
                    "source_type": "unknown",
                    "source_columns": [],
                    "transformation": "",
                }
            )
    return pd.DataFrame(rows)


def quality_order_from_labels(
    labels: list[str],
    requested: str | None = None,
) -> tuple[list[str], dict[str, int], str]:
    unique = sorted({str(label) for label in labels})
    if requested:
        order = [item.strip() for item in requested.split(",") if item.strip()]
        missing = sorted(set(unique) - set(order))
        if missing:
            raise ValueError(f"quality-order 未覆盖质量标签: {missing}")
        return order, {label: index for index, label in enumerate(order)}, "cli_quality_order"

    known_orders = [
        ["A", "B", "C", "D", "E"],
        ["excellent", "good", "fair", "poor"],
        ["优", "良", "中", "差"],
        ["优秀", "良好", "合格", "不合格"],
        ["high", "medium", "low"],
        ["1", "2", "3", "4", "5"],
    ]
    for known in known_orders:
        if set(unique).issubset(set(known)):
            order = [label for label in known if label in unique]
            return order, {label: index for index, label in enumerate(order)}, "known_quality_order"

    try:
        numeric = sorted(unique, key=lambda value: float(value))
        return numeric, {label: index for index, label in enumerate(numeric)}, "numeric_ascending"
    except ValueError:
        order = sorted(unique)
        return order, {label: index for index, label in enumerate(order)}, "lexical_fallback"
