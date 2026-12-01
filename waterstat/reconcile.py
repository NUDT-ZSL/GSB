"""对账：不使用任何统计对象，逐条扫描全表统计真实命中行数与真实分区集合。"""

from __future__ import annotations

import sqlite3
from typing import Any

from .config import PipelineConfig
from .db import reading_rows
from .predicate import partition_id_for_batch, row_matches


def scan_query_truth(
    conn: sqlite3.Connection, query: dict[str, Any], year: int
) -> dict[str, Any]:
    """逐条扫描 readings 全表求值查询谓词（纯 Python 逐行，不走统计对象/索引估算）。"""
    predicates = query["predicates"]
    true_rows = 0
    hb_rows = 0
    true_partitions: set[str] = set()
    true_hb_partitions: set[str] = set()
    hb_predicates = [p for p in predicates if p["column"] != "inspection_result"]
    scanned = 0
    for record in reading_rows(conn, fetch_batch=4096):
        scanned += 1
        if row_matches(record, predicates):
            true_rows += 1
            true_partitions.add(
                partition_id_for_batch(record["batch_no"], year)
            )
        if row_matches(record, hb_predicates):
            hb_rows += 1
            true_hb_partitions.add(
                partition_id_for_batch(record["batch_no"], year)
            )
    return {
        "scanned_rows": scanned,
        "true_rows": true_rows,
        "true_hb_rows": hb_rows,
        "true_partitions": sorted(true_partitions),
        "true_hb_partitions": sorted(true_hb_partitions),
    }


def reconcile_queries(
    conn: sqlite3.Connection,
    queries: list[dict[str, Any]],
    estimates_payload: dict[str, Any],
    config: PipelineConfig,
) -> dict[str, Any]:
    """对每条查询做扫描对账，计算相对偏差与裁剪错位分区清单。"""
    estimates_by_id = {
        est["query_id"]: est for est in estimates_payload["estimates"]
    }
    threshold = config.dev_threshold
    records: list[dict[str, Any]] = []
    over_threshold_ids: list[str] = []
    partition_mismatch_ids: list[str] = []
    embedded_checks: list[dict[str, Any]] = []

    for query in queries:
        qid = query["query_id"]
        truth = scan_query_truth(conn, query, config.gen.year)
        est = estimates_by_id[qid]
        est_rows = float(est["estimated_rows"])
        true_rows = truth["true_rows"]
        abs_error = abs(est_rows - true_rows)
        # 稳定相对偏差：真值为 0 时以 1 行为分母，避免除零并放大“凭空估计”
        relative_deviation = abs_error / max(true_rows, 1)
        standard_relative = (
            abs_error / true_rows if true_rows > 0 else None
        )

        est_partitions = set(est["hit_partitions_est"])
        # 分区裁剪只由分区键（batch）与强相关维度（household）决定；
        # 检定结果是分区内过滤条件，不参与分区裁剪，故错位清单以 H+B 真实分区为准。
        true_partitions = set(truth["true_hb_partitions"])
        query_result_partitions = set(truth["true_partitions"])
        naive_partitions = set(est["naive_pruned_partitions"])
        missing_partitions = sorted(true_partitions - est_partitions)
        extra_partitions = sorted(est_partitions - true_partitions)
        naive_missing = sorted(true_partitions - naive_partitions)
        naive_extra = sorted(naive_partitions - true_partitions)
        partition_mismatch = bool(missing_partitions or extra_partitions)
        over = relative_deviation > threshold
        if over:
            over_threshold_ids.append(qid)
        if partition_mismatch:
            partition_mismatch_ids.append(qid)

        embedded_rows = int(query.get("embedded_true_rows", -1))
        embedded_parts = set(query.get("embedded_true_partitions", []))
        embedded_ok = (
            embedded_rows == true_rows
            and embedded_parts == query_result_partitions
        )
        embedded_checks.append(
            {
                "query_id": qid,
                "embedded_true_rows": embedded_rows,
                "scan_true_rows": true_rows,
                "embedded_partitions_match": embedded_parts == true_partitions,
                "rows_match": embedded_rows == true_rows,
                "ok": embedded_ok,
            }
        )

        records.append(
            {
                "query_id": qid,
                "stratum": query.get("stratum"),
                "predicate_combo": query.get("predicate_combo"),
                "estimated_rows": est_rows,
                "estimated_selectivity": est["estimated_selectivity"],
                "true_rows": true_rows,
                "true_hb_rows": truth["true_hb_rows"],
                "pair_estimated_rows": (
                    round(float(est["pair_trace"]["pair_rows_est"]), 4)
                    if est.get("pair_trace")
                    else None
                ),
                "pair_relative_deviation": (
                    round(
                        abs(
                            float(est["pair_trace"]["pair_rows_est"])
                            - truth["true_hb_rows"]
                        )
                        / max(truth["true_hb_rows"], 1),
                        6,
                    )
                    if est.get("pair_trace")
                    else None
                ),
                "abs_error_rows": round(abs_error, 4),
                "relative_deviation": round(relative_deviation, 6),
                "standard_relative_deviation": (
                    round(standard_relative, 6)
                    if standard_relative is not None
                    else None
                ),
                "threshold": threshold,
                "over_threshold": over,
                "estimated_partitions": est["hit_partitions_est"],
                "true_partitions": truth["true_partitions"],
                "true_hb_partitions": truth["true_hb_partitions"],
                "query_result_partitions": truth["true_partitions"],
                "missing_partitions": missing_partitions,
                "extra_partitions": extra_partitions,
                "partition_mismatch": partition_mismatch,
                "naive_partitions": est["naive_pruned_partitions"],
                "naive_missing_partitions": naive_missing,
                "naive_extra_partitions": naive_extra,
                "naive_partition_count": est["partition_count_naive"],
                "stats_partition_count": est["partition_count_stats"],
                "true_partition_count": len(true_partitions),
                "stats_used": [
                    {"stats_id": u["stats_id"], "pair_id": u["pair_id"],
                     "version": u["version"], "mode": u["mode"]}
                    for u in est["used_stats"]
                ],
                "embedded_truth_check": embedded_ok,
            }
        )

    return {
        "reconciler": "waterstat-scan-reconcile-1.0",
        "method": "full-table row-by-row scan without statistics objects",
        "threshold": threshold,
        "n_queries": len(records),
        "records": records,
        "over_threshold_ids": over_threshold_ids,
        "partition_mismatch_ids": partition_mismatch_ids,
        "embedded_checks": embedded_checks,
        "all_embedded_truth_consistent": all(c["ok"] for c in embedded_checks),
        "summary": {
            "over_threshold_count": len(over_threshold_ids),
            "partition_mismatch_count": len(partition_mismatch_ids),
            "max_relative_deviation": max(r["relative_deviation"] for r in records),
            "mean_relative_deviation": round(
                sum(r["relative_deviation"] for r in records) / len(records), 6
            ),
            "total_naive_partition_slots": sum(
                r["naive_partition_count"] for r in records
            ),
            "total_stats_partition_slots": sum(
                r["stats_partition_count"] for r in records
            ),
            "total_true_partition_slots": sum(
                r["true_partition_count"] for r in records
            ),
        },
    }
