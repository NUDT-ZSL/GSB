"""逐查询裁决：谓词 -> 覆盖判定 -> 代价估算 -> 唯一路径。"""

from __future__ import annotations

import sqlite3
from typing import Any

from .config import IndexDecl
from .cost import (
    DistributionStats,
    collect_stats,
    hit_count,
    index_path_cost,
    seqscan_cost,
)
from .coverage import analyze_all_indexes
from .predicates import parse_template

SEQSCAN_ID = "SEQSCAN"


def detect_degenerate(template: dict[str, Any], predicates: list[Any], stats: DistributionStats) -> str | None:
    """识别业务约定的退化查询：空前缀，或时段闭区间覆盖全表。"""
    by_column = {predicate.column: predicate for predicate in predicates if predicate.active}
    station_predicate = next(
        (predicate for predicate in predicates if predicate.column == "station_code"),
        None,
    )
    if station_predicate is None or not station_predicate.active or station_predicate.value == "":
        return "degenerate_empty_station_prefix"
    time_predicate = by_column.get("obs_time")
    if (
        time_predicate is not None
        and time_predicate.kind == "closed_range"
        and stats.min_obs_time is not None
        and stats.max_obs_time is not None
        and time_predicate.value <= stats.min_obs_time
        and time_predicate.value_to >= stats.max_obs_time
    ):
        return "degenerate_full_time_range"
    return None


def index_tie_key(cost: dict[str, Any]) -> tuple[Any, ...]:
    """确定性平局裁决：总代价 -> 键比较 -> 回表页 -> 索引页 -> seek 列数 -> 站点首列优先 -> 路径名。"""
    return (
        int(cost["total_cost"]),
        int(cost["components"]["key_comparisons"]),
        int(cost["components"]["table_page_reads"]),
        int(cost["components"]["index_page_reads"]),
        -int(cost.get("seek_prefix_length", 0)),
        0 if cost.get("leading_column") == "station_code" else 1,
        str(cost["path_id"]),
    )


def choose_decision(
    degenerate_reason: str | None,
    seq_cost: dict[str, Any],
    index_costs: list[dict[str, Any]],
) -> dict[str, Any]:
    seq_total = int(seq_cost["total_cost"])
    ranked = sorted(index_costs, key=index_tie_key)
    # 只有首列前缀真正被谓词覆盖、可形成 seek 的索引才有资格成为裁决路径；
    # 首列未覆盖的索引（如对照 idx_batch_time）仅输出代价明细，不参与赢家选择。
    eligible_ranked = [cost for cost in ranked if bool(cost.get("eligible"))]
    best_index = eligible_ranked[0] if eligible_ranked else None
    best_index_total = int(best_index["total_cost"]) if best_index else None

    cost_would_choose = SEQSCAN_ID
    if best_index is not None and best_index_total is not None and best_index_total < seq_total:
        cost_would_choose = str(best_index["path_id"])

    if degenerate_reason is not None:
        # 业务硬规则：退化形状直接短路顺序扫描（候选代价仍完整保留以便复算与对照）。
        chosen = SEQSCAN_ID
        rule = "degenerate_guard"
        fallback_reason = degenerate_reason
        guard = True
    elif best_index is not None and best_index_total is not None and best_index_total < seq_total:
        chosen = str(best_index["path_id"])
        rule = "cost_comparison_index_wins"
        fallback_reason = None
        guard = False
    else:
        chosen = SEQSCAN_ID
        rule = "cost_comparison_seqscan_wins"
        fallback_reason = (
            "cost_not_favorable_to_index：所有候选索引总代价均不低于顺序扫描基准"
            f"（最优索引 {best_index['path_id'] if best_index else '-'} "
            f"{best_index_total} >= SEQSCAN {seq_total}）"
        )
        guard = False

    chosen_cost = seq_cost if chosen == SEQSCAN_ID else next(
        cost for cost in index_costs if cost["path_id"] == chosen
    )
    return {
        "chosen_path_id": chosen,
        "path_kind": "seqscan" if chosen == SEQSCAN_ID else "composite_index",
        "decision_rule": rule,
        "degenerate_guard": guard,
        "degenerate_reason": degenerate_reason,
        "fallback_reason": fallback_reason,
        "seqscan_total_cost": seq_total,
        "best_index_path_id": best_index["path_id"] if best_index else None,
        "best_index_total_cost": best_index_total,
        "cost_gap_best_index_minus_seq": (
            best_index_total - seq_total if best_index_total is not None else None
        ),
        "cost_would_choose_without_guard": cost_would_choose,
        "chosen_total_cost": int(chosen_cost["total_cost"]),
        "tie_break_order": [cost["path_id"] for cost in eligible_ranked],
        "all_candidate_cost_order": [cost["path_id"] for cost in ranked],
        "eligible_index_order": [cost["path_id"] for cost in eligible_ranked],
    }


def adjudicate_query(
    conn: sqlite3.Connection,
    template: dict[str, Any],
    index_decls: list[IndexDecl],
    stats: DistributionStats | None = None,
    snapshot_batch_no: int | None = None,
) -> dict[str, Any]:
    """对单条查询完成全部裁决步骤，返回可 JSON 序列化的完整裁决包。"""
    predicates = parse_template(template)
    if stats is None:
        stats = collect_stats(conn)

    degenerate_reason = detect_degenerate(template, predicates, stats)
    total_hits = hit_count(conn, predicates)

    coverages = analyze_all_indexes(index_decls, predicates, conn)
    seq_cost = seqscan_cost(predicates, stats, total_hits)
    index_costs = [
        index_path_cost(
            decl.name,
            list(decl.columns),
            coverage,
            predicates,
            stats,
            total_hits,
            conn,
        )
        for decl, coverage in zip(index_decls, coverages)
    ]
    decision = choose_decision(degenerate_reason, seq_cost, index_costs)

    return {
        "query_id": template["query_id"],
        "title": template.get("title", ""),
        "template": template,
        "snapshot_batch_no": snapshot_batch_no,
        "predicates": [predicate.to_dict() for predicate in predicates],
        "degenerate": degenerate_reason is not None,
        "degenerate_reason": degenerate_reason,
        "hit_count": total_hits,
        "distribution": {
            "total_rows": stats.total_rows,
            "min_obs_time": stats.min_obs_time,
            "max_obs_time": stats.max_obs_time,
            "table_pages": stats.table_pages,
            "page_size": stats.page_size,
        },
        "coverage": {"indexes": coverages},
        "costs": {"seqscan": seq_cost, "indexes": index_costs},
        "decision": decision,
    }


def decision_fingerprint(package: dict[str, Any]) -> dict[str, Any]:
    """提取裁决中可比较的核心结论（用于增量重估 vs 全量重算一致性核对）。"""
    decision = package["decision"]
    return {
        "query_id": package["query_id"],
        "degenerate_reason": package.get("degenerate_reason"),
        "hit_count": package["hit_count"],
        "chosen_path_id": decision["chosen_path_id"],
        "path_kind": decision["path_kind"],
        "decision_rule": decision["decision_rule"],
        "fallback_reason": decision["fallback_reason"],
        "chosen_total_cost": decision["chosen_total_cost"],
        "seqscan_total_cost": decision["seqscan_total_cost"],
        "candidate_costs": [
            {"path_id": cost["path_id"], "total_cost": cost["total_cost"]}
            for cost in package["costs"]["indexes"]
        ],
        "coverage_signature": [
            {
                "index_name": coverage["index_name"],
                "eligible_for_seek": coverage["eligible_for_seek"],
                "leading_covered": coverage["leading_covered"],
                "seek_columns": coverage["seek_columns"],
                "roles": [column["seek_role"] for column in coverage["column_reports"]],
            }
            for coverage in package["coverage"]["indexes"]
        ],
    }
