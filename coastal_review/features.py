"""Deterministic segment-quarter feature engineering and missing ledger."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .contracts import NUMERIC_FEATURE_SPECS, InputBundle


EXCLUDED_COLUMNS = {
    "segment_id", "quarter_index", "quarter_label", "quarter_order", "quarter_key",
    "observation_date", "split", "split_raw", "label", "label_raw", "label_code",
    "error_cause", "cause_family", "cause_code", "fusion_error_flag",
    "review_conclusion", "reviewer", "review_note",
}

KEY_ATTRIBUTION_FEATURES = [
    "shoreline_retreat_m",
    "profile_elevation_diff_mean_m",
    "profile_area_change_m2",
    "wet_sand_width_m",
    "vegetation_cover_change_ratio",
    "bare_rock_exposure_ratio",
]

DECISIVE_ATTRIBUTION_FEATURES = [
    "shoreline_retreat_m",
    "profile_elevation_diff_mean_m",
    "profile_area_change_m2",
    "wet_sand_width_m",
]

CATEGORICAL_CANONICAL = ["segment_type", "shoreline_material", "region"]


@dataclass
class FeatureBundle:
    numeric: pd.DataFrame
    categorical: pd.DataFrame
    numeric_cols: list[str]
    categorical_cols: list[str]
    raw_numeric_cols: list[str]
    quarter_ledger: pd.DataFrame
    segment_ledger: pd.DataFrame
    segment_ids: list[str]
    key_feature_cols: list[str] = field(default_factory=list)
    decisive_feature_cols: list[str] = field(default_factory=list)

    def model_frame(self) -> pd.DataFrame:
        frame = self.numeric.join(self.categorical, how="left")
        return frame


def _zh_feature_name(column: str) -> str:
    spec = NUMERIC_FEATURE_SPECS.get(column)
    return spec["zh"] if spec else column


def _aggregate_segment(group: pd.DataFrame, raw_cols: list[str]) -> dict[str, Any]:
    group = group.sort_values("quarter_order", na_position="last", kind="stable")
    n_rows = len(group)
    x = np.arange(n_rows, dtype=float)
    result: dict[str, Any] = {"n_quarters": int(n_rows)}

    for column in raw_cols:
        values = pd.to_numeric(group[column], errors="coerce").to_numpy(dtype=float, na_value=np.nan)
        valid_mask = ~np.isnan(values)
        valid_count = int(valid_mask.sum())
        prefix = f"{column}__"
        result[f"{prefix}missing_count"] = int(n_rows - valid_count)
        result[f"{prefix}missing_rate"] = float((n_rows - valid_count) / max(n_rows, 1))
        result[f"{prefix}last_missing"] = float(np.isnan(values[-1])) if n_rows else 1.0

        if valid_count:
            valid_values = values[valid_mask]
            result[f"{prefix}mean"] = float(np.mean(valid_values))
            result[f"{prefix}std"] = float(np.std(valid_values, ddof=1)) if valid_count >= 2 else 0.0
            result[f"{prefix}min"] = float(np.min(valid_values))
            result[f"{prefix}max"] = float(np.max(valid_values))
            result[f"{prefix}range"] = float(np.max(valid_values) - np.min(valid_values))
            result[f"{prefix}first_valid"] = float(valid_values[0])
            result[f"{prefix}last_valid"] = float(valid_values[-1])
            result[f"{prefix}delta_last_first"] = float(valid_values[-1] - valid_values[0])
            if valid_count >= 2:
                slope = float(np.polyfit(x[valid_mask], valid_values, 1)[0])
                result[f"{prefix}slope"] = slope
            else:
                result[f"{prefix}slope"] = 0.0

        adjacent_jumps: list[float] = []
        for index in range(n_rows - 1):
            if not np.isnan(values[index]) and not np.isnan(values[index + 1]):
                adjacent_jumps.append(abs(float(values[index + 1] - values[index])))
        if adjacent_jumps:
            result[f"{prefix}max_abs_qoq_jump"] = float(max(adjacent_jumps))
            result[f"{prefix}mean_abs_qoq_jump"] = float(np.mean(adjacent_jumps))
        else:
            result[f"{prefix}max_abs_qoq_jump"] = 0.0
            result[f"{prefix}mean_abs_qoq_jump"] = 0.0

    return result


def build_features(bundle: InputBundle) -> FeatureBundle:
    if bundle.observations is None or "segment_id" not in bundle.observations.columns:
        raise ValueError("输入中缺少逐岸段逐季次观测表")

    obs = bundle.observations.copy()
    obs["segment_id"] = obs["segment_id"].astype(str).str.strip()
    obs = obs[obs["segment_id"].ne("") & obs["segment_id"].str.lower().ne("nan")]

    raw_numeric_cols: list[str] = []
    for column in obs.columns:
        if column in EXCLUDED_COLUMNS:
            continue
        converted = pd.to_numeric(obs[column], errors="coerce")
        non_empty = obs[column].map(lambda value: value is not None and str(value).strip() not in {"", "nan", "None", "NA"})
        denominator = max(int(non_empty.sum()), 1)
        if float(converted.notna().sum()) / denominator >= 0.75:
            obs[column] = converted
            raw_numeric_cols.append(column)
    raw_numeric_cols = sorted(set(raw_numeric_cols))

    if "quarter_order" not in obs.columns:
        from .timeutil import add_quarter_keys

        obs = add_quarter_keys(obs)
    obs = obs.sort_values(["segment_id", "quarter_order"], na_position="last", kind="stable").reset_index(drop=True)

    tracked_count = len(raw_numeric_cols)
    quarter_rows: list[dict[str, Any]] = []
    for _, row in obs.iterrows():
        missing_features = [column for column in raw_numeric_cols if pd.isna(row[column])]
        quarter_label = row.get("quarter_label")
        if quarter_label is None or (isinstance(quarter_label, float) and pd.isna(quarter_label)) or str(quarter_label).strip() == "":
            quarter_label = row.get("quarter_key", "")
        quarter_rows.append({
            "segment_id": row["segment_id"],
            "quarter_order": None if pd.isna(row.get("quarter_order")) else int(row["quarter_order"]),
            "quarter_label": str(quarter_label),
            "missing_feature_items": ";".join(_zh_feature_name(column) for column in missing_features),
            "missing_feature_codes": ";".join(missing_features),
            "missing_count": len(missing_features),
            "tracked_feature_count": tracked_count,
            "missing_ratio": len(missing_features) / tracked_count if tracked_count else 0.0,
        })
    quarter_ledger = pd.DataFrame(quarter_rows)

    aggregated: dict[str, dict[str, Any]] = {}
    for segment_id, group in obs.groupby("segment_id", sort=True):
        aggregated[str(segment_id)] = _aggregate_segment(group, raw_numeric_cols)
    numeric = pd.DataFrame.from_dict(aggregated, orient="index")
    numeric.index.name = "segment_id"
    numeric = numeric.replace([np.inf, -np.inf], np.nan)
    numeric_cols = sorted(column for column in numeric.columns if column != "n_quarters")
    numeric = numeric[["n_quarters", *numeric_cols]]
    numeric_cols = ["n_quarters", *numeric_cols]

    segment_ids = sorted(set(numeric.index) | set(obs["segment_id"]))
    if bundle.labels is not None and "segment_id" in bundle.labels.columns:
        segment_ids = sorted(set(segment_ids) | set(bundle.labels["segment_id"].astype(str)))
    if bundle.metadata is not None and "segment_id" in bundle.metadata.columns:
        segment_ids = sorted(set(segment_ids) | set(bundle.metadata["segment_id"].astype(str)))
    numeric = numeric.reindex(segment_ids)

    cat_source_parts: list[pd.DataFrame] = []
    obs_cat_cols = [c for c in CATEGORICAL_CANONICAL if c in obs.columns]
    if obs_cat_cols:
        cat_source = obs[["segment_id", *obs_cat_cols]].copy()
        for column in obs_cat_cols:
            cat_source[column] = cat_source[column].astype("string")
        cat_source_parts.append(cat_source.drop_duplicates("segment_id"))
    if bundle.metadata is not None:
        meta_cols = [c for c in CATEGORICAL_CANONICAL if c in bundle.metadata.columns]
        if meta_cols:
            meta = bundle.metadata[["segment_id", *meta_cols]].copy()
            for column in meta_cols:
                meta[column] = meta[column].astype("string")
            cat_source_parts.append(meta.drop_duplicates("segment_id"))

    extra_cat_cols: list[str] = []
    for column in obs.columns:
        if column in EXCLUDED_COLUMNS or column in CATEGORICAL_CANONICAL or column in raw_numeric_cols:
            continue
        if obs[column].dtype == object or pd.api.types.is_string_dtype(obs[column]):
            nunique = obs[column].nunique(dropna=True)
            if 1 < nunique <= 24:
                extra_cat_cols.append(column)
    extra_cat_cols = sorted(extra_cat_cols)[:8]
    for column in extra_cat_cols:
        cat_source_parts.append(obs[["segment_id", column]].copy().drop_duplicates("segment_id"))

    categorical = pd.DataFrame(index=pd.Index(segment_ids, name="segment_id"))
    categorical_cols: list[str] = []
    for column in CATEGORICAL_CANONICAL + extra_cat_cols:
        values = pd.Series(pd.NA, index=segment_ids, dtype="object")
        for part in cat_source_parts:
            if column in part.columns:
                mapping = part.dropna(subset=[column]).drop_duplicates("segment_id").set_index("segment_id")[column]
                values = values.combine_first(mapping.reindex(segment_ids))
        categorical[column] = values.fillna("未知").astype(str)
        categorical_cols.append(column)

    segment_ledger_rows: list[dict[str, Any]] = []
    quarter_grouped = quarter_ledger.groupby("segment_id", sort=True)
    key_present = [column for column in KEY_ATTRIBUTION_FEATURES if column in raw_numeric_cols]
    decisive_present = [column for column in DECISIVE_ATTRIBUTION_FEATURES if column in raw_numeric_cols]
    for segment_id in segment_ids:
        if segment_id in quarter_grouped.groups:
            qledger = quarter_grouped.get_group(segment_id)
            n_quarters = int(len(qledger))
            missing_cells = int(qledger["missing_count"].sum())
            missing_items = sorted({
                item for items in qledger["missing_feature_codes"]
                for item in str(items).split(";") if item
            })
            key_missing = 0
            key_total = 0
            for column in key_present:
                key_total += n_quarters
                key_missing += int(obs[(obs["segment_id"] == segment_id)][column].isna().sum())
            decisive_missing = 0
            decisive_total = 0
            for column in decisive_present:
                decisive_total += n_quarters
                decisive_missing += int(obs[(obs["segment_id"] == segment_id)][column].isna().sum())
        else:
            n_quarters = int(numeric.loc[segment_id, "n_quarters"]) if segment_id in numeric.index and pd.notna(numeric.loc[segment_id, "n_quarters"]) else 0
            missing_cells = 0
            missing_items = []
            key_missing = 0
            key_total = len(key_present) * max(n_quarters, 1)
            decisive_missing = 0
            decisive_total = len(decisive_present) * max(n_quarters, 1)
        total_cells = n_quarters * tracked_count
        missing_ratio = missing_cells / total_cells if total_cells else 0.0
        key_missing_ratio = key_missing / key_total if key_total else 0.0
        decisive_missing_ratio = decisive_missing / decisive_total if decisive_total else 0.0
        segment_ledger_rows.append({
            "segment_id": segment_id,
            "n_quarters": n_quarters,
            "tracked_feature_count": tracked_count,
            "missing_cells": missing_cells,
            "total_feature_cells": total_cells,
            "missing_cell_ratio": round(missing_ratio, 6),
            "missing_feature_count": len(missing_items),
            "missing_feature_items": ";".join(_zh_feature_name(item) for item in missing_items),
            "missing_feature_codes": ";".join(missing_items),
            "key_feature_missing_ratio": round(key_missing_ratio, 6),
            "decisive_feature_missing_ratio": round(decisive_missing_ratio, 6),
            "high_missing": bool(missing_ratio > 0.20),
        })
    segment_ledger = pd.DataFrame(segment_ledger_rows).set_index("segment_id")

    return FeatureBundle(
        numeric=numeric,
        categorical=categorical,
        numeric_cols=numeric_cols,
        categorical_cols=categorical_cols,
        raw_numeric_cols=raw_numeric_cols,
        quarter_ledger=quarter_ledger,
        segment_ledger=segment_ledger,
        segment_ids=segment_ids,
        key_feature_cols=key_present,
        decisive_feature_cols=decisive_present,
    )
