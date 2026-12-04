"""查询求值与独立基准核对内核。

两条互相独立的聚合路径：
- 裁剪路径：只对 `decide_partitions` 判定命中的叶子分区表执行聚合；
- 基准路径：对分区描述表中的全部叶子分区表执行同一套有效过滤条件聚合
  （全量分区扫描，独立于裁剪决策与命中清单）。

核对粒度到 分区 × 年龄段键：任一不一致即判定 MISMATCH，定位具体分区与年龄段，
并在账目中拒绝放行该次裁剪结果（result_released=0）。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from .config import GeneratorConfig
from .normalize import NormalizedQuery, normalize_query_params
from .partitions import quote_ident
from .prune import (
    PartitionDecision,
    build_predicate_expr,
    decide_partitions,
    hit_partition_records,
    total_scan_rows,
)


@dataclass
class BandAgg:
    people: dict[str, int] = field(default_factory=dict)
    matched_rows: int = 0

    def band_people(self, band: str) -> int:
        return int(self.people.get(band, 0))


def _effective_where(norm: NormalizedQuery) -> tuple[str, list[Any]]:
    """构造聚合 SQL 的有效过滤子句与参数（归一失败的条件已按安全策略丢弃）。"""
    clauses: list[str] = []
    params: list[Any] = []
    if norm.province_code is not None:
        clauses.append("province_code = ?")
        params.append(norm.province_code)
    month = norm.month
    if month.mode == "eq" and month.ym is not None:
        clauses.append("stat_month = ?")
        params.append(month.ym)
    elif month.mode == "range" and month.lo is not None and month.hi is not None:
        clauses.append("stat_month BETWEEN ? AND ?")
        params.extend([month.lo, month.hi])
    if norm.age_band is not None:
        clauses.append("age_band = ?")
        params.append(norm.age_band)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return where, params


def scan_partitions(
    conn: sqlite3.Connection,
    partitions: list[PartitionDecision | dict[str, Any]],
    norm: NormalizedQuery,
) -> dict[str, BandAgg]:
    """对给定叶子分区逐一执行年龄段分组聚合，返回 partition_id -> BandAgg。"""
    where_sql, params = _effective_where(norm)
    result: dict[str, BandAgg] = {}
    for partition in partitions:
        if isinstance(partition, PartitionDecision):
            partition_id = partition.partition_id
            table_name = partition.table_name
        else:
            partition_id = partition["partition_id"]
            table_name = partition["table_name"]
        sql = (
            f"SELECT age_band AS band, SUM(person_count) AS people, COUNT(*) AS rows "
            f"FROM {quote_ident(table_name)}{where_sql} GROUP BY age_band"
        )
        agg = BandAgg()
        for row in conn.execute(sql, params):
            agg.people[row["band"]] = int(row["people"] or 0)
            agg.matched_rows += int(row["rows"] or 0)
        result[partition_id] = agg
    return result


def zero_filled_age(agg: dict[str, BandAgg], partition_ids: list[str], band_keys: list[str]) -> dict[str, int]:
    totals = {band: 0 for band in band_keys}
    for pid in partition_ids:
        part = agg.get(pid)
        if part is None:
            continue
        for band, people in part.people.items():
            totals[band] = totals.get(band, 0) + people
    return totals


def compare_paths(
    decisions: list[PartitionDecision],
    pruned_contrib: dict[str, BandAgg],
    baseline_contrib: dict[str, BandAgg],
    band_keys: list[str],
) -> dict[str, Any]:
    """逐分区 × 年龄段核对，返回结论、汇总与定位明细。"""
    hit_ids = [d.partition_id for d in decisions if d.hit]
    all_ids = [d.partition_id for d in decisions]

    pruned_age = zero_filled_age(pruned_contrib, hit_ids, band_keys)
    baseline_age = zero_filled_age(baseline_contrib, all_ids, band_keys)
    for band in baseline_age:
        pruned_age.setdefault(band, 0)
    for band in pruned_age:
        baseline_age.setdefault(band, 0)

    pruned_total = sum(pruned_age.values())
    baseline_total = sum(baseline_age.values())
    pruned_rows = sum(pruned_contrib.get(pid, BandAgg()).matched_rows for pid in hit_ids)
    baseline_rows = sum(baseline_contrib.get(pid, BandAgg()).matched_rows for pid in all_ids)

    mismatches: list[dict[str, Any]] = []
    for decision in decisions:
        pid = decision.partition_id
        pruned_part = pruned_contrib.get(pid) if decision.hit else None
        baseline_part = baseline_contrib.get(pid, BandAgg())
        observed_bands = set(band_keys)
        observed_bands.update(baseline_part.people.keys())
        if pruned_part is not None:
            observed_bands.update(pruned_part.people.keys())
        for band in sorted(observed_bands):
            pv = pruned_part.band_people(band) if pruned_part else 0
            bv = baseline_part.band_people(band)
            if pv != bv:
                mismatches.append(
                    {
                        "partition_id": pid,
                        "province_code": decision.province_code,
                        "stat_month": decision.stat_month,
                        "age_band": band,
                        "pruned_people": pv,
                        "baseline_people": bv,
                        "delta": pv - bv,
                    }
                )

    rows_mismatch: list[dict[str, Any]] = []
    for decision in decisions:
        pid = decision.partition_id
        pruned_rows_here = (
            pruned_contrib.get(pid, BandAgg()).matched_rows if decision.hit else 0
        )
        baseline_rows_here = baseline_contrib.get(pid, BandAgg()).matched_rows
        if pruned_rows_here != baseline_rows_here:
            rows_mismatch.append(
                {
                    "partition_id": pid,
                    "province_code": decision.province_code,
                    "stat_month": decision.stat_month,
                    "pruned_rows": pruned_rows_here,
                    "baseline_rows": baseline_rows_here,
                }
            )

    verdict = "MATCH" if not mismatches and not rows_mismatch and pruned_total == baseline_total else "MISMATCH"
    return {
        "verdict": verdict,
        "mismatches": mismatches,
        "rows_mismatch": rows_mismatch,
        "pruned_age": pruned_age,
        "baseline_age": baseline_age,
        "pruned_people_total": pruned_total,
        "baseline_people_total": baseline_total,
        "matched_rows_pruned": pruned_rows,
        "matched_rows_baseline": baseline_rows,
    }


def evaluate_query(
    conn: sqlite3.Connection,
    cfg: GeneratorConfig,
    template: dict[str, Any],
    registry: list[dict[str, Any]],
) -> dict[str, Any]:
    """执行单条查询的完整核验流水线，返回可直接落账的 payload。"""
    query_id = template["query_id"]
    raw_params = template["params"]

    norm = normalize_query_params(raw_params, cfg)
    predicate_expr, predicate_kind = build_predicate_expr(norm)
    decisions = decide_partitions(registry, norm)

    hit_decisions = [d for d in decisions if d.hit]
    pruned_contrib = scan_partitions(conn, hit_decisions, norm)
    baseline_contrib = scan_partitions(conn, decisions, norm)

    band_keys = [band.key for band in cfg.age_bands]
    comparison = compare_paths(decisions, pruned_contrib, baseline_contrib, band_keys)

    baseline_scanned_rows = sum(int(row["row_count"]) for row in registry)
    scanned_rows = total_scan_rows(decisions)
    hit_partitions = hit_partition_records(decisions)

    payload = {
        "query_id": query_id,
        "seq": template.get("seq", 0),
        "template_name": template.get("template_name"),
        "raw_params": raw_params,
        "norm_snapshot": norm.normalized_snapshot(),
        "norm_steps": [step.to_dict() for step in norm.steps],
        "predicate_expr": predicate_expr,
        "predicate_kind": predicate_kind,
        "fallback_code": norm.fallback_code,
        "fallback_reasons": norm.fallback_reasons,
        "fallback_count": 1 if norm.needs_fallback else 0,
        "hit_partitions": hit_partitions,
        "decisions": [d.to_dict() for d in decisions],
        "scanned_rows": scanned_rows,
        "baseline_scanned_rows": baseline_scanned_rows,
        "pruned_people_total": comparison["pruned_people_total"],
        "baseline_people_total": comparison["baseline_people_total"],
        "pruned_age": comparison["pruned_age"],
        "baseline_age": comparison["baseline_age"],
        "matched_rows_pruned": comparison["matched_rows_pruned"],
        "matched_rows_baseline": comparison["matched_rows_baseline"],
        "verdict": comparison["verdict"],
        "mismatches": comparison["mismatches"],
        "rows_mismatch": comparison["rows_mismatch"],
        "run_status": "completed",
    }
    return payload
