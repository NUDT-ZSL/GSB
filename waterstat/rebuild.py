"""依据偏差清单选择性重建受影响列对的多列统计对象。

- 从 v1 对账的超限查询及其估算轨迹中定位被使用的统计对象 pair_id；
- 仅对受影响 pair 用 v2 画像重建并令版本号 +1；
- 未受影响对象原样保留（同一对象字典、版本不变）；
- 对同一批查询重算估计与对账，输出前后对比、首个超限转未超限查询与仍超限数。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .config import PipelineConfig
from .multicol import build_pair_stats


def affected_pair_ids(
    reconciliation_v1: dict[str, Any], estimates_v1: dict[str, Any]
) -> list[str]:
    """偏差清单 -> 受影响列对（按首次出现顺序去重）。"""
    est_by_id = {e["query_id"]: e for e in estimates_v1["estimates"]}
    affected: list[str] = []
    for record in reconciliation_v1["records"]:
        if not record["over_threshold"]:
            continue
        est = est_by_id[record["query_id"]]
        for used in est.get("used_stats", []):
            pair_id = used["pair_id"]
            if pair_id not in affected:
                affected.append(pair_id)
    return affected


def rebuild_registry(
    conn: sqlite3.Connection,
    registry_v1: dict[str, dict[str, Any]],
    correlation: dict[str, Any],
    affected: list[str],
    config: PipelineConfig,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (新注册表, 重建清单, 保留清单)。"""
    corr_by_pair = {p["pair_id"]: p for p in correlation["pairs_ranked"]}
    registry_final = dict(registry_v1)
    rebuilt: list[dict[str, Any]] = []
    retained: list[dict[str, Any]] = []

    for pair_id, stats in registry_v1.items():
        if pair_id in affected:
            corr_info = corr_by_pair.get(pair_id, {})
            col_a, col_b = stats["column_order"]
            new_version = int(stats["version"]) + 1
            new_stats = build_pair_stats(
                conn,
                col_a,
                col_b,
                corr_value=float(stats.get("corr_value", corr_info.get("coefficient", 0.0))),
                profile=config.profile_v2,
                version=new_version,
                seed=config.gen.seed,
                year=config.gen.year,
            )
            new_stats["corr_method"] = corr_info.get("method")
            registry_final[pair_id] = new_stats
            rebuilt.append(
                {
                    "pair_id": pair_id,
                    "stats_id_before": stats["stats_id"],
                    "stats_id_after": new_stats["stats_id"],
                    "version_before": stats["version"],
                    "version_after": new_stats["version"],
                    "profile_before": stats["profile"]["name"],
                    "profile_after": new_stats["profile"]["name"],
                    "joint_cells_exact": len(new_stats["joint_freq"]),
                    "approx_groups": len(new_stats["approx_groups"]),
                    "encoded_bytes": new_stats["memory"]["encoded_bytes"],
                }
            )
        else:
            retained.append(
                {
                    "pair_id": pair_id,
                    "stats_id": stats["stats_id"],
                    "version": stats["version"],
                    "profile": stats["profile"]["name"],
                    "reason": "未出现在偏差清单的估算轨迹中，保留不变",
                }
            )
    return registry_final, rebuilt, retained


def convergence_comparison(
    reconciliation_v1: dict[str, Any],
    reconciliation_final: dict[str, Any],
) -> dict[str, Any]:
    """逐查询前后偏差对比与收敛结论。"""
    v1_by_id = {r["query_id"]: r for r in reconciliation_v1["records"]}
    v2_by_id = {r["query_id"]: r for r in reconciliation_final["records"]}
    threshold = reconciliation_v1["threshold"]
    per_query: list[dict[str, Any]] = []
    first_recovered: str | None = None
    recovered: list[str] = []
    still_over: list[str] = []
    worsened: list[str] = []

    for qid in v1_by_id:  # 保持查询清单顺序
        r1 = v1_by_id[qid]
        r2 = v2_by_id[qid]
        over1 = bool(r1["over_threshold"])
        over2 = bool(r2["over_threshold"])
        dev1 = float(r1["relative_deviation"])
        dev2 = float(r2["relative_deviation"])
        transition = "over->ok" if over1 and not over2 else (
            "ok->over" if not over1 and over2 else (
                "over->over" if over1 and over2 else "ok->ok"
            )
        )
        if over1 and not over2:
            recovered.append(qid)
            if first_recovered is None:
                first_recovered = qid
        if over2:
            still_over.append(qid)
        if dev2 > dev1 + 1e-9:
            worsened.append(qid)
        per_query.append(
            {
                "query_id": qid,
                "stratum": r1.get("stratum"),
                "relative_deviation_v1": dev1,
                "relative_deviation_v2": dev2,
                "pair_relative_deviation_v1": r1.get("pair_relative_deviation"),
                "pair_relative_deviation_v2": r2.get("pair_relative_deviation"),
                "abs_error_v1": r1["abs_error_rows"],
                "abs_error_v2": r2["abs_error_rows"],
                "true_rows": r2["true_rows"],
                "true_hb_rows": r2.get("true_hb_rows"),
                "over_v1": over1,
                "over_v2": over2,
                "transition": transition,
                "improved": dev2 < dev1 - 1e-9,
                "partition_mismatch_v1": r1["partition_mismatch"],
                "partition_mismatch_v2": r2["partition_mismatch"],
            }
        )

    over_v1_ids = reconciliation_v1["over_threshold_ids"]
    pair_dev_v1 = [
        r["pair_relative_deviation"]
        for r in reconciliation_v1["records"]
        if r.get("pair_relative_deviation") is not None
    ]
    pair_dev_v2 = [
        r["pair_relative_deviation"]
        for r in reconciliation_final["records"]
        if r.get("pair_relative_deviation") is not None
    ]
    return {
        "threshold": threshold,
        "per_query": per_query,
        "over_threshold_ids_v1": over_v1_ids,
        "recovered_ids": recovered,
        "first_recovered_query_id": first_recovered,
        "still_over_threshold_ids": still_over,
        "still_over_count": len(still_over),
        "recovered_count": len(recovered),
        "worsened_query_ids": worsened,
        "max_deviation_v1": reconciliation_v1["summary"]["max_relative_deviation"],
        "max_deviation_v2": reconciliation_final["summary"]["max_relative_deviation"],
        "mean_deviation_v1": reconciliation_v1["summary"]["mean_relative_deviation"],
        "mean_deviation_v2": reconciliation_final["summary"]["mean_relative_deviation"],
        "max_pair_deviation_v1": max(pair_dev_v1) if pair_dev_v1 else None,
        "max_pair_deviation_v2": max(pair_dev_v2) if pair_dev_v2 else None,
        "mean_pair_deviation_v1": (
            round(sum(pair_dev_v1) / len(pair_dev_v1), 6) if pair_dev_v1 else None
        ),
        "mean_pair_deviation_v2": (
            round(sum(pair_dev_v2) / len(pair_dev_v2), 6) if pair_dev_v2 else None
        ),
        "pair_converged": bool(pair_dev_v2) and max(pair_dev_v2) <= 1e-6,
        "converged": (
            len(recovered) >= 1
            and bool(pair_dev_v2)
            and max(pair_dev_v2) <= 1e-6
            and reconciliation_final["summary"]["mean_relative_deviation"]
            < reconciliation_v1["summary"]["mean_relative_deviation"]
        ),
    }
