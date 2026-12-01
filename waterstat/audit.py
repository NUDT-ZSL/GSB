"""独立于主估算路径的联合选择率核算实现。

本模块只读取多列统计对象的序列化内容（联合频度 joint_freq 与桶边界 buckets），
用独立编写的区间重叠/插值逻辑复算 `A=eq AND B BETWEEN lo AND hi` 的联合选择率，
再与主路径写入 estimates 的 pair_trace 结果逐查询比对。

比对超容差时输出统计对象标识与谓词组合，供计量员定位不一致项。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import PipelineConfig
from .snapshot import atomic_write_json


def independent_joint_selectivity(
    stats: dict[str, Any], cat_value: str, lo: int, hi: int
) -> dict[str, Any]:
    """仅依据统计对象的联合频度与桶边界复算联合选择率（独立实现）。

    规则（与主路径同一业务口径，但代码独立书写）：
    1. categories_a 为确定性字典序，下标即类别秩；
    2. batch 整数范围谓词映射到半开区间 [lo, hi+1)，与桶 [edge_lo, edge_hi) 求重叠；
    3. 完整覆盖桶直接取该 (类别秩, 桶号) 联合频度；部分覆盖桶按重叠长度比例插值；
    4. 求和除以 n_rows 得选择率；命中分区由桶内 month_values 与范围相交得到。
    """
    n_rows = int(stats["n_rows"])
    cat_rank = {code: idx for idx, code in enumerate(stats["categories_a"])}
    if cat_value not in cat_rank:
        return {
            "selectivity": None,
            "rows": None,
            "hit_partitions": [],
            "status": "category_not_in_stats",
            "used_cells": [],
        }
    rank = cat_rank[cat_value]

    freq_lookup: dict[tuple[int, int], int] = {}
    for row in stats.get("joint_freq", []):
        freq_lookup[(int(row[0]), int(row[1]))] = int(row[2])
    approx_members = {
        (int(member[0]), int(member[1]))
        for group in stats.get("approx_groups", [])
        for member in group.get("members", [])
    }

    pred_left = float(lo)
    pred_right = float(hi) + 1.0
    total_rows = 0.0
    hit_partitions: list[str] = []
    used_cells: list[dict[str, Any]] = []
    approx_touched: list[dict[str, Any]] = []

    for bucket in stats.get("buckets", []):
        b_index = int(bucket["bucket_index"])
        b_left = float(bucket["edge_lo"])
        b_right = float(bucket["edge_hi"])
        overlap_left = max(pred_left, b_left)
        overlap_right = min(pred_right, b_right)
        overlap = overlap_right - overlap_left
        if overlap <= 0.0:
            continue
        width = b_right - b_left
        ratio = overlap / width if width > 0 else 1.0
        ratio = min(1.0, max(0.0, ratio))

        if stats.get("b_mode") == "numeric":
            cell_key = (rank, b_index)
            if cell_key in approx_members:
                approx_touched.append({"cat_rank": rank, "bucket_index": b_index})
            cell_count = freq_lookup.get(cell_key, 0)
            weighted = cell_count * ratio
            total_rows += weighted
            used_cells.append(
                {
                    "bucket_index": b_index,
                    "joint_count": cell_count,
                    "overlap_ratio": round(ratio, 8),
                    "weighted_rows": round(weighted, 6),
                }
            )
            if cell_count > 0 and weighted > 1e-9:
                for pid, month in zip(
                    bucket.get("partition_ids", []), bucket.get("month_values", [])
                ):
                    if lo <= int(month) <= hi and pid not in hit_partitions:
                        hit_partitions.append(pid)

    if approx_touched:
        status = "approx_covered_independent_cannot_recompute_exact"
    else:
        status = "ok"
    return {
        "selectivity": total_rows / n_rows if n_rows else 0.0,
        "rows": total_rows,
        "hit_partitions": sorted(hit_partitions),
        "status": status,
        "approx_touched": approx_touched,
        "used_cells": used_cells,
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run_audit(
    *,
    stats_path: Path,
    queries_path: Path,
    estimates_path: Path,
    report_path: Path,
    tol: float = 1e-6,
) -> dict[str, Any]:
    """执行逐查询独立核算与比对，写出审计报告。"""
    stats_payload = _load_json(stats_path)
    if isinstance(stats_payload, dict) and "stats_objects" in stats_payload:
        stats_objects = stats_payload["stats_objects"]
    else:
        stats_objects = stats_payload
    registry = {obj["pair_id"]: obj for obj in stats_objects}
    queries = _load_json(queries_path)
    estimates_payload = _load_json(estimates_path)
    estimates_by_id = {e["query_id"]: e for e in estimates_payload["estimates"]}

    target_pair = "household_code__batch_no"
    stats = registry.get(target_pair)
    if stats is None:
        for obj in stats_objects:
            cols = {obj["columns"]["a_primary"], obj["columns"]["b_other"]}
            if {"household_code", "batch_no"} <= cols:
                stats = obj
                break
    if stats is None:
        raise RuntimeError("审计找不到 household_code__batch_no 多列统计对象")

    results: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    for query in queries:
        qid = query["query_id"]
        preds = {p["column"]: p for p in query["predicates"]}
        hh = preds["household_code"]
        batch = preds["batch_no"]
        combo = query.get("predicate_combo", "")

        audit = independent_joint_selectivity(
            stats, hh["value"], int(batch["lo"]), int(batch["hi"])
        )
        main_est = estimates_by_id[qid]
        main_pair_sel = float(main_est["pair_selectivity"])
        audit_sel = audit["selectivity"]
        if audit_sel is None:
            diff = None
            match = False
        else:
            diff = abs(audit_sel - main_pair_sel)
            match = diff <= tol

        row_match = True
        main_pair_rows = None
        if main_est.get("pair_trace"):
            main_pair_rows = main_est["pair_trace"].get("pair_rows_est")
            if audit["rows"] is not None and main_pair_rows is not None:
                row_match = abs(float(audit["rows"]) - float(main_pair_rows)) <= max(
                    1e-6, tol * stats["n_rows"]
                )

        entry = {
            "query_id": qid,
            "stratum": query.get("stratum"),
            "stats_object_id": stats["stats_id"],
            "pair_id": stats["pair_id"],
            "stats_version": stats["version"],
            "predicate_combo": combo,
            "predicate_detail": {
                "household_code": hh["value"],
                "batch_range": [int(batch["lo"]), int(batch["hi"])],
            },
            "main_pair_selectivity": main_pair_sel,
            "audit_pair_selectivity": (
                round(audit_sel, 10) if audit_sel is not None else None
            ),
            "abs_diff": round(diff, 12) if diff is not None else None,
            "selectivity_match": bool(match),
            "rows_match": bool(row_match),
            "audit_status": audit["status"],
            "audit_hit_partitions": audit["hit_partitions"],
            "main_hit_partitions": main_est.get("hit_partitions_est"),
        }
        entry["match"] = bool(match and row_match and audit["status"] == "ok")
        results.append(entry)
        if not entry["match"]:
            mismatches.append(
                {
                    "query_id": qid,
                    "stats_object_id": stats["stats_id"],
                    "pair_id": stats["pair_id"],
                    "predicate_combo": combo,
                    "main_pair_selectivity": main_pair_sel,
                    "audit_pair_selectivity": entry["audit_pair_selectivity"],
                    "abs_diff": entry["abs_diff"],
                    "audit_status": audit["status"],
                }
            )

    report = {
        "auditor": "waterstat-independent-audit-1.0",
        "rule": "recompute joint selectivity solely from stats joint_freq + bucket boundaries",
        "tol": tol,
        "stats_object_id": stats["stats_id"],
        "stats_version": stats["version"],
        "n_queries": len(results),
        "matched_count": sum(1 for r in results if r["match"]),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "results": results,
        "all_match": not mismatches,
    }
    atomic_write_json(report_path, report)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="独立联合选择率核算")
    parser.add_argument("--root", type=Path, default=PipelineConfig.root)
    parser.add_argument(
        "--stats",
        type=Path,
        default=None,
        help="多列统计对象 JSON（默认 output/stats_objects.json）",
    )
    parser.add_argument("--queries", type=Path, default=None)
    parser.add_argument("--estimates", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--tol", type=float, default=PipelineConfig.audit_tol)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root
    report = run_audit(
        stats_path=args.stats or root / "output" / "stats_objects.json",
        queries_path=args.queries or root / "output" / "queries.json",
        estimates_path=args.estimates or root / "output" / "estimates_final.json",
        report_path=args.report or root / "output" / "audit_report.json",
        tol=args.tol,
    )
    print(
        f"[audit] {report['matched_count']}/{report['n_queries']} 查询复算一致，"
        f"不一致 {report['mismatch_count']} 项；报告: output/audit_report.json"
    )
    for mismatch in report["mismatches"]:
        print(
            f"[audit] MISMATCH {mismatch['query_id']} "
            f"{mismatch['stats_object_id']} :: {mismatch['predicate_combo']} "
            f"diff={mismatch['abs_diff']}"
        )
    return 0 if report["all_match"] else 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
