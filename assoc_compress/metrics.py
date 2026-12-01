"""行长度分布、截断统计与访存连续性指标。"""

from __future__ import annotations

from typing import Any

import numpy as np


QUANTILES = (0.0, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99, 1.0)
QUANTILE_NAMES = ("p0_min", "p25", "p50_median", "p75", "p90", "p95", "p99", "p100_max")


def row_length_distribution(counts: np.ndarray) -> dict[str, Any]:
    """候选行长度的最小值/最大值/分位数等分布统计。"""

    values = np.asarray(counts, dtype=np.float64).reshape(-1)
    if values.size == 0:
        return {"n_rows": 0, "min": None, "max": None, "mean": None, "std": None,
                "quantiles": {name: None for name in QUANTILE_NAMES}}
    quantile_values = np.quantile(values, QUANTILES, method="linear")
    return {
        "n_rows": int(values.size),
        "min": int(values.min()),
        "max": int(values.max()),
        "mean": float(values.mean()),
        "std": float(values.std()),
        "sum": int(values.sum()),
        "quantiles": {
            name: float(value) for name, value in zip(QUANTILE_NAMES, quantile_values)
        },
    }


def _run_stats(positions: list[int]) -> dict[str, int | float]:
    """统计一组升序位置的连续段数与相邻顺序访问对。"""

    if not positions:
        return {"n": 0, "runs": 0, "sequential_pairs": 0, "adjacent_pairs": 0,
                "span": 0, "run_length_sum": 0}
    runs = 1
    sequential_pairs = 0
    for previous, current in zip(positions, positions[1:]):
        if current == previous + 1:
            sequential_pairs += 1
        else:
            runs += 1
    return {
        "n": len(positions),
        "runs": runs,
        "sequential_pairs": sequential_pairs,
        "adjacent_pairs": len(positions) - 1,
        "span": positions[-1] - positions[0] + 1,
        "run_length_sum": len(positions),
    }


def continuity_metrics(associations: Any, compression: Any) -> dict[str, Any]:
    """比较原始散落布局与压缩连续布局的访存连续性。

    原始布局：候选按观测顺序存放在一维数组中，读取某一地物行需要按
    ``src_pos`` 随机 gather；统计每行在原始数组中的连续段数与相邻位置
    连续对比例。压缩布局：每行保留候选占据 ``[offsets[r], offsets[r+1])``
    单一连续区间，行内相邻记录在存储中严格相邻。
    """

    row = np.asarray(associations.row)
    src_pos = np.asarray(associations.src_pos)
    n_rows = int(associations.n_features)

    orig_runs_total = 0
    orig_seq_pairs = 0
    orig_adj_pairs = 0
    orig_span_sum = 0
    orig_nonempty_rows = 0
    for row_index in range(n_rows):
        positions = np.sort(src_pos[row == row_index]).tolist()
        stats = _run_stats(positions)
        if stats["n"] > 0:
            orig_nonempty_rows += 1
        orig_runs_total += int(stats["runs"])
        orig_seq_pairs += int(stats["sequential_pairs"])
        orig_adj_pairs += int(stats["adjacent_pairs"])
        orig_span_sum += int(stats["span"])

    offsets = np.asarray(compression.offsets, dtype=np.int64)
    kept_counts = np.asarray(compression.kept_counts, dtype=np.int64)
    kept_total = int(kept_counts.sum())
    comp_runs_total = int(np.count_nonzero(kept_counts > 0))
    comp_adj_pairs = max(kept_total - comp_runs_total, 0)
    comp_seq_pairs = comp_adj_pairs

    def ratio(numerator: int, denominator: int) -> float:
        return float(numerator / denominator) if denominator else 1.0

    original = {
        "layout": "scattered_observation_order",
        "total_records": int(len(row)),
        "nonempty_rows": orig_nonempty_rows,
        "runs_total": orig_runs_total,
        "avg_run_length": float(len(row) / orig_runs_total) if orig_runs_total else 0.0,
        "sequential_pair_ratio": ratio(orig_seq_pairs, orig_adj_pairs),
        "random_access_pair_ratio": ratio(orig_adj_pairs - orig_seq_pairs, orig_adj_pairs),
        "weighted_span_density": float(len(row) / orig_span_sum) if orig_span_sum else 0.0,
        "sum_minmax_spans": orig_span_sum,
    }
    compressed = {
        "layout": "contiguous_row_compressed",
        "total_records": kept_total,
        "nonempty_rows": comp_runs_total,
        "runs_total": comp_runs_total,
        "avg_run_length": float(kept_total / comp_runs_total) if comp_runs_total else 0.0,
        "sequential_pair_ratio": ratio(comp_seq_pairs, comp_adj_pairs),
        "random_access_pair_ratio": 0.0,
        "weighted_span_density": 1.0 if kept_total else 0.0,
        "sum_minmax_spans": kept_total,
        "core_record_stride_bytes": 8 + 8 + 8,  # oid int64 + frame int64 + conf float64
    }

    improvement = {
        "sequential_pair_ratio_gain": compressed["sequential_pair_ratio"] - original["sequential_pair_ratio"],
        "span_density_gain": compressed["weighted_span_density"] - original["weighted_span_density"],
        "runs_per_record_original": float(orig_runs_total / len(row)) if len(row) else 0.0,
        "runs_per_record_compressed": float(comp_runs_total / kept_total) if kept_total else 0.0,
        "records_removed_by_topk": int(len(row) - kept_total),
        "removed_fraction": float((len(row) - kept_total) / len(row)) if len(row) else 0.0,
    }
    return {"original_scattered": original, "compressed_contiguous": compressed, "improvement": improvement}


def truncation_summary(row_table: list[dict[str, Any]]) -> dict[str, Any]:
    """从逐行账本汇总截断行与丢弃候选。"""

    truncated = [item for item in row_table if int(item["dropped_count"]) > 0]
    empty_rows = [item for item in row_table if int(item["cand_count"]) == 0]
    zero_cap_rows = [item for item in row_table if int(item["keep_k"]) == 0]
    fully_dropped_rows = [
        item for item in row_table
        if int(item["cand_count"]) > 0 and int(item["kept_count"]) == 0
    ]
    return {
        "n_rows": len(row_table),
        "truncated_rows": len(truncated),
        "empty_rows": len(empty_rows),
        "zero_cap_config_rows": len(zero_cap_rows),
        "fully_dropped_rows": len(fully_dropped_rows),
        "total_candidates": int(sum(int(item["cand_count"]) for item in row_table)),
        "total_kept": int(sum(int(item["kept_count"]) for item in row_table)),
        "total_dropped": int(sum(int(item["dropped_count"]) for item in row_table)),
        "truncated_row_feature_ids": [int(item["feature_id"]) for item in truncated],
        "empty_row_feature_ids": [int(item["feature_id"]) for item in empty_rows],
        "fully_dropped_feature_ids": [int(item["feature_id"]) for item in fully_dropped_rows],
    }
