"""Build the unified feature matrix and per-column transform records.

Categorical columns receive stable integer codes: the distinct raw strings
are sorted by Unicode code point and mapped to ``0..C-1``, so encoding is
identical across runs and independent of k / grouping choices.

Numeric columns are z-scored *inside each grouping group* by default
(requirement 1).  A second bundle with global z-scores is built for the
cross-group classification neighborhood, where group-local scales would
not be comparable.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Any

import numpy as np

from .dataio import LoadedTable


@dataclass
class FeatureBundle:
    matrix: np.ndarray
    columns: list[dict[str, str]]
    row_ids: list[str]
    row_lines: list[int]
    table_index: list[int]
    group_keys: list[str]
    vessel_labels: list[str]
    category_maps: dict[str, dict[str, int]]
    transform_records: dict[str, Any]
    numeric_scope: str

    def id_to_pos(self) -> dict[str, int]:
        return {shard_id: pos for pos, shard_id in enumerate(self.row_ids)}


def _category_maps(table: LoadedTable, cat_cols: list[str]) -> dict[str, dict[str, int]]:
    maps: dict[str, dict[str, int]] = {}
    for col in cat_cols:
        categories = sorted({row.categories[col] for row in table.rows})
        maps[col] = {value: code for code, value in enumerate(categories)}
    return maps


def build_bundle(
    table: LoadedTable,
    params: dict[str, Any],
    numeric_scope: str = "group",
) -> FeatureBundle:
    """Build a feature bundle.

    ``numeric_scope`` is ``"group"`` for within-group z-scores (LOF path)
    or ``"global"`` for whole-table z-scores (classification path).
    """
    columns_cfg = params["columns"]
    cat_cols = list(columns_cfg["categorical"])
    num_cols = list(columns_cfg["numeric"])
    eps = float(params["distance"].get("eps", 1e-12))

    category_maps = _category_maps(table, cat_cols)
    n_rows = len(table.rows)
    n_cols = len(cat_cols) + len(num_cols)
    matrix = np.zeros((n_rows, n_cols), dtype=np.float64)

    matrix_columns: list[dict[str, str]] = []
    for j, col in enumerate(cat_cols):
        code_map = category_maps[col]
        for i, row in enumerate(table.rows):
            matrix[i, j] = code_map[row.categories[col]]
        matrix_columns.append({"name": col, "kind": "categorical"})

    transform_columns: list[dict[str, Any]] = []
    for col in cat_cols:
        code_map = category_maps[col]
        ordered = sorted(code_map, key=lambda value: code_map[value])
        transform_columns.append(
            {
                "column": col,
                "kind": "categorical",
                "encoding": "stable_sorted_integer",
                "tie_break": "raw_string_unicode_codepoint_ascending",
                "n_categories": len(ordered),
                "categories": ordered,
                "code_map": code_map,
                "matrix_column_index": cat_cols.index(col),
                "distance_usage": "mismatch_indicator_weighted",
            }
        )

    group_stats: dict[str, dict[str, dict[str, float]]] = {}
    num_offset = len(cat_cols)
    for j, col in enumerate(num_cols):
        col_index = num_offset + j
        raw_values = np.array([row.numerics[col] for row in table.rows], dtype=np.float64)
        stats_by_group: dict[str, dict[str, float]] = {}

        if numeric_scope == "global":
            groups = ["__GLOBAL__"]
            assignments = [0] * n_rows
        else:
            groups = sorted({row.group for row in table.rows})
            group_to_idx = {g: idx for idx, g in enumerate(groups)}
            assignments = [group_to_idx[row.group] for row in table.rows]

        scaled = np.zeros_like(raw_values)
        for g_idx, group_key in enumerate(groups):
            mask = np.array([a == g_idx for a in assignments], dtype=bool)
            values = raw_values[mask]
            mean = float(np.mean(values)) if values.size else 0.0
            std = float(np.std(values, ddof=0)) if values.size else 0.0
            scale = std if std > eps else 1.0
            scaled[mask] = (raw_values[mask] - mean) / scale
            stats_by_group[group_key] = {
                "n": int(values.size),
                "mean": mean,
                "std_population": std,
                "scale_used": float(scale),
                "zero_variance_fallback": bool(std <= eps),
                "standardization": "zscore",
            }

        for i, value in enumerate(scaled):
            matrix[i, col_index] = value
        matrix_columns.append({"name": col, "kind": "numeric"})
        group_stats[col] = stats_by_group

        transform_columns.append(
            {
                "column": col,
                "kind": "numeric",
                "standardization": "zscore_within_group" if numeric_scope == "group" else "zscore_global",
                "scale_rule": "population_std; zero-variance group uses scale=1.0",
                "matrix_column_index": col_index,
                "distance_usage": "squared_z_difference_weighted",
                "groups": stats_by_group,
            }
        )

    transform_records = {
        "numeric_scope": numeric_scope,
        "matrix_layout": "categorical_integer_codes_first_then_numeric_zscores",
        "columns": transform_columns,
    }

    return FeatureBundle(
        matrix=matrix,
        columns=matrix_columns,
        row_ids=[row.raw_id for row in table.rows],
        row_lines=[row.line for row in table.rows],
        table_index=list(range(n_rows)),
        group_keys=[row.group for row in table.rows],
        vessel_labels=[row.vessel_label for row in table.rows],
        category_maps=category_maps,
        transform_records=transform_records,
        numeric_scope=numeric_scope,
    )


def nonfinite_rows(bundle: FeatureBundle) -> list[int]:
    """Return bundle row positions whose matrix row contains non-finite values."""
    bad: list[int] = []
    for i in range(bundle.matrix.shape[0]):
        if not np.all(np.isfinite(bundle.matrix[i])):
            bad.append(i)
    return bad
