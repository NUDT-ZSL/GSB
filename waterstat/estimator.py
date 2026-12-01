"""主估算路径：用强相关列对多列统计修正多条件谓词联合选择率。

组合规则（与独立核算实现 audit.py 相互独立）：
1. 为每条查询选择覆盖谓词最多的统计对象（查询的 H 等值 + B 范围由
   household_code__batch_no 对象覆盖，走联合频度/桶内插值或回退修正）；
2. 其余谓词（检定结果等值）使用单列类别直方图选择率；
3. 总选择率 = 强相关列对联合选择率 × 其余单列谓词选择率（合取独立性组合，
   这是优化器对未建联合统计谓词的标准处理；偏差由对账环节量化并驱动重建）。
"""

from __future__ import annotations

from typing import Any

from .config import COLUMN_INSPECTION
from .histograms import categorical_selectivity
from .multicol import evaluate_pair_range
from .predicate import (
    get_predicate,
    predicate_combo_string,
    range_partition_ids,
)


def _select_stats_for_query(
    query: dict[str, Any], registry: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """选择覆盖查询谓词最多的统计对象，返回 (选中对象, 覆盖明细)。

    排序键：覆盖谓词数 -> 是否同时覆盖等值与范围谓词 -> 列对相关系数。
    """
    predicates = query["predicates"]
    predicate_columns = {p["column"] for p in predicates}
    coverage_info: list[dict[str, Any]] = []
    best: dict[str, Any] | None = None
    best_key: tuple = (-1, False, -1.0)
    for pair_id, stats in registry.items():
        stat_cols = {
            stats["columns"]["a_primary"],
            stats["columns"]["b_other"],
        }
        covered = sorted(predicate_columns & stat_cols)
        score = len(covered)
        covered_ops = {
            (p["column"], p["op"])
            for p in predicates
            if p["column"] in stat_cols
        }
        covers_eq_and_range = any(op == "eq" for _, op in covered_ops) and any(
            op == "between" for _, op in covered_ops
        )
        corr_value = float(stats.get("corr_value", 0.0))
        key = (score, covers_eq_and_range, corr_value)
        coverage_info.append(
            {
                "pair_id": pair_id,
                "stats_id": stats["stats_id"],
                "version": stats["version"],
                "covered_columns": covered,
                "score": score,
                "covers_eq_and_range": covers_eq_and_range,
                "corr_value": corr_value,
            }
        )
        if key > best_key:
            best_key = key
            best = stats
    return best, coverage_info


def estimate_queries(
    queries: list[dict[str, Any]],
    registry: dict[str, dict[str, Any]],
    histograms: dict[str, Any],
    *,
    year: int = 2024,
) -> dict[str, Any]:
    """对同一批查询生成估计选择率、命中分区清单与命中行数估计。"""
    n_rows = int(histograms["n_rows"])
    estimates: list[dict[str, Any]] = []

    for query in queries:
        qid = query["query_id"]
        predicates = query["predicates"]
        household_pred = get_predicate(predicates, "household_code")
        batch_pred = get_predicate(predicates, "batch_no")
        inspection_pred = get_predicate(predicates, COLUMN_INSPECTION)

        stats, coverage = _select_stats_for_query(query, registry)
        pair_trace: dict[str, Any] | None = None
        pair_sel = 1.0
        if stats is not None and household_pred is not None and batch_pred is not None:
            pair_trace = evaluate_pair_range(
                stats,
                household_pred["value"],
                int(batch_pred["lo"]),
                int(batch_pred["hi"]),
                histograms=histograms,
                year=year,
            )
            pair_sel = float(pair_trace["pair_sel"])

        insp_sel = 1.0
        if inspection_pred is not None:
            insp_sel = categorical_selectivity(
                histograms, COLUMN_INSPECTION, inspection_pred["value"]
            )

        query_sel = pair_sel * insp_sel
        estimated_rows = query_sel * n_rows

        naive_partitions = (
            range_partition_ids(int(batch_pred["lo"]), int(batch_pred["hi"]), year)
            if batch_pred is not None
            else []
        )
        hit_partitions_est = (
            pair_trace["hit_partitions"] if pair_trace is not None else naive_partitions
        )

        used_stats = []
        if pair_trace is not None:
            used_stats.append(
                {
                    "stats_id": pair_trace["stats_id"],
                    "pair_id": pair_trace["pair_id"],
                    "version": pair_trace["version"],
                    "mode": pair_trace["mode"],
                    "pair_sel": round(pair_trace["pair_sel"], 10),
                    "pair_rows_est": round(pair_trace["pair_rows_est"], 4),
                    "correlation_correction_factor": pair_trace[
                        "correlation_correction_factor"
                    ],
                    "approx_hits": pair_trace["approx_hits"],
                }
            )

        estimates.append(
            {
                "query_id": qid,
                "stratum": query.get("stratum"),
                "predicate_combo": query.get(
                    "predicate_combo", predicate_combo_string(predicates)
                ),
                "predicates": predicates,
                "n_table_rows": n_rows,
                "estimated_selectivity": round(query_sel, 10),
                "estimated_rows": round(estimated_rows, 4),
                "estimated_rows_rounded": round(estimated_rows),
                "inspection_selectivity": round(insp_sel, 10),
                "pair_selectivity": round(pair_sel, 10),
                "naive_pruned_partitions": naive_partitions,
                "hit_partitions_est": hit_partitions_est,
                "partition_count_naive": len(naive_partitions),
                "partition_count_stats": len(hit_partitions_est),
                "used_stats": used_stats,
                "pair_trace": pair_trace,
                "stats_coverage": coverage,
            }
        )

    return {
        "estimator": "waterstat-main-estimator-1.0",
        "n_queries": len(estimates),
        "estimates": estimates,
    }
