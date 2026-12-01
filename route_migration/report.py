from __future__ import annotations

from typing import Any

from .analysis import aggregate_tier_usage
from .common import rounded_score
from .config import TIERS, TIER_LABELS_ZH


def safe_rate(count: int, total: int) -> float:
    return rounded_score(count / total, 6) if total else 0.0


def human_bytes(value: int) -> str:
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    amount = float(value)
    for unit in units:
        if abs(amount) < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(amount)} {unit}"
            return f"{amount:.2f} {unit}"
        amount /= 1024
    return f"{value} B"


def _hit_comparison(
    resources: list[dict[str, Any]],
    events: list[dict[str, Any]],
    state: dict[str, Any],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    resource_by_id = {resource["resource_id"]: resource for resource in resources}
    final_snapshot = state["resource_snapshot"]
    total = len(events)
    before_hits = {tier: 0 for tier in TIERS}
    after_hits = {tier: 0 for tier in TIERS}
    region_stats: dict[str, dict[str, int]] = {}

    for event in events:
        resource_id = event["resource_id"]
        before_tier = resource_by_id[resource_id]["tier"]
        after_tier = final_snapshot[resource_id]["layer"]
        before_hits[before_tier] += 1
        after_hits[after_tier] += 1
        region = event.get("region", "unknown")
        region_row = region_stats.setdefault(
            region,
            {"region": region, "total_requests": 0, "before_edge_hits": 0, "after_edge_hits": 0},
        )
        region_row["total_requests"] += 1
        if before_tier == "edge":
            region_row["before_edge_hits"] += 1
        if after_tier == "edge":
            region_row["after_edge_hits"] += 1

    initial_usage = aggregate_tier_usage(resources)
    tier_rows: list[dict[str, Any]] = []
    for tier in TIERS:
        capacity = int(config["capacity_limits_bytes"][tier])
        before_used = initial_usage[tier]["used_bytes"]
        after_used = int(state["tiers"][tier]["used_bytes"])
        before_count = initial_usage[tier]["resource_count"]
        after_count = int(state["tiers"][tier]["resource_count"])
        before_rate = safe_rate(before_hits[tier], total)
        after_rate = safe_rate(after_hits[tier], total)
        tier_rows.append(
            {
                "tier": tier,
                "tier_label_zh": TIER_LABELS_ZH[tier],
                "capacity_bytes": capacity,
                "before": {
                    "resource_count": before_count,
                    "used_bytes": before_used,
                    "remaining_bytes": capacity - before_used,
                    "utilization_rate": safe_rate(before_used, capacity),
                    "direct_hit_count": before_hits[tier],
                    "hit_rate": before_rate,
                },
                "after": {
                    "resource_count": after_count,
                    "used_bytes": after_used,
                    "remaining_bytes": capacity - after_used,
                    "utilization_rate": safe_rate(after_used, capacity),
                    "direct_hit_count": after_hits[tier],
                    "hit_rate": after_rate,
                },
                "capacity_delta": {
                    "resource_count_delta": after_count - before_count,
                    "used_bytes_delta": after_used - before_used,
                    "remaining_bytes_delta": (capacity - after_used) - (capacity - before_used),
                },
                "hit_delta": {
                    "hit_count_delta": after_hits[tier] - before_hits[tier],
                    "hit_rate_delta": rounded_score(after_rate - before_rate, 6),
                },
            }
        )

    edge_before = before_hits["edge"]
    edge_after = after_hits["edge"]
    edge_summary = {
        "total_requests": total,
        "direct_hit_definition": "每条请求按资源在统计时点的唯一归属层级计入该层级直接命中；edge 命中率单独表示终端边缘缓存直接命中。",
        "before": {
            "edge_direct_hit_count": edge_before,
            "edge_hit_rate": safe_rate(edge_before, total),
            "edge_miss_backhaul_count": total - edge_before,
            "edge_miss_rate": safe_rate(total - edge_before, total),
            "all_tier_direct_hit_count": total,
            "all_tier_direct_hit_rate": 1.0,
        },
        "after": {
            "edge_direct_hit_count": edge_after,
            "edge_hit_rate": safe_rate(edge_after, total),
            "edge_miss_backhaul_count": total - edge_after,
            "edge_miss_rate": safe_rate(total - edge_after, total),
            "all_tier_direct_hit_count": total,
            "all_tier_direct_hit_rate": 1.0,
        },
        "delta": {
            "edge_direct_hit_count_delta": edge_after - edge_before,
            "edge_hit_rate_delta": rounded_score(
                safe_rate(edge_after, total) - safe_rate(edge_before, total), 6
            ),
            "edge_miss_backhaul_count_delta": (total - edge_after) - (total - edge_before),
        },
    }
    region_rows = sorted(
        region_stats.values(),
        key=lambda row: (row["region"]),
    )
    for row in region_rows:
        row["before_edge_hit_rate"] = safe_rate(row["before_edge_hits"], row["total_requests"])
        row["after_edge_hit_rate"] = safe_rate(row["after_edge_hits"], row["total_requests"])
        row["edge_hit_count_delta"] = row["after_edge_hits"] - row["before_edge_hits"]
        row["edge_hit_rate_delta"] = rounded_score(
            row["after_edge_hit_rate"] - row["before_edge_hit_rate"], 6
        )
    return tier_rows, edge_summary, region_rows


def build_migration_report(
    config: dict[str, Any],
    resources: list[dict[str, Any]],
    events: list[dict[str, Any]],
    analysis: dict[str, Any],
    plan: dict[str, Any],
    state: dict[str, Any],
    reconciliation: dict[str, Any],
) -> dict[str, Any]:
    tier_rows, edge_summary, region_rows = _hit_comparison(
        resources, events, state, config
    )
    heat_rows = analysis["heat"]["rows"]
    report = {
        "report_schema_version": 1,
        "seed": int(config["seed"]),
        "stats_cutoff_ms": int(config["stats_cutoff_ms"]),
        "decay_parameters": analysis["heat"]["parameters"],
        "heat_threshold": int(config["heat_threshold"]),
        "batch_bandwidth_bytes": int(config["batch_bandwidth_bytes"]),
        "generated_stage": "completed" if state.get("status") == "completed" else state.get("status"),
        "summary": {
            "resource_count": len(resources),
            "event_count": len(events),
            "heat_resource_count": len(heat_rows),
            "eviction_candidate_count": analysis["candidates"]["candidate_count"],
            "recall_record_count": analysis["recalls"]["record_count"],
            "batch_count": plan["batch_count"],
            "planned_operation_count": plan["planned_operation_count"],
            "total_transfer_bytes": plan["total_transfer_bytes"],
            "executed_batch_count": sum(
                1 for item in state["batch_progress"] if item["status"] == "completed"
            ),
            "reconciliation_ok": reconciliation["ok"],
        },
        "capacity_before": analysis["capacity"],
        "tier_comparison": tier_rows,
        "edge_hit_summary": edge_summary,
        "region_edge_hit_comparison": region_rows,
        "heat_ranking_top_20": heat_rows[:20],
        "eviction_candidates": analysis["candidates"]["rows"],
        "recall_records": analysis["recalls"]["rows"],
        "batch_plan_summary": [
            {
                "batch_no": batch["batch_no"],
                "batch_id": batch["batch_id"],
                "direction": batch["direction"],
                "direction_label_zh": batch["direction_label_zh"],
                "operation_kind": batch["operation_kind"],
                "migration_path": batch["migration_path"],
                "resource_count": batch["resource_count"],
                "total_bytes": batch["total_bytes"],
                "resource_ids": batch["resource_ids"],
            }
            for batch in plan["batches"]
        ],
        "reconciliation": reconciliation,
    }
    return report


def _markdown_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 文化路线平台分层迁移报告")
    lines.append("")
    lines.append(
        f"- 固定种子：`{report['seed']}`；统计截止时刻：`{report['stats_cutoff_ms']}`"
    )
    lines.append(
        f"- 衰减口径：`{report['decay_parameters']['sort_rule']}`；"
        f"系数 `{report['decay_parameters']['decay_base']}`，窗口 "
        f"`{report['decay_parameters']['decay_window_ms']} ms`"
    )
    lines.append(
        f"- 热度阈值：`{report['heat_threshold']}`；每批带宽预算："
        f"`{human_bytes(report['batch_bandwidth_bytes'])}`"
    )
    lines.append(
        f"- 事件数：`{report['summary']['event_count']}`；资源数："
        f"`{report['summary']['resource_count']}`；批次：`{report['summary']['batch_count']}`"
    )
    lines.append(
        f"- 对账结论：{'通过' if report['summary']['reconciliation_ok'] else '未通过'}"
    )
    lines.append("")

    lines.append("## 层级容量与命中对比")
    rows = []
    for tier in report["tier_comparison"]:
        before = tier["before"]
        after = tier["after"]
        hit = tier["hit_delta"]
        rows.append(
            [
                f"{tier['tier_label_zh']} (`{tier['tier']}`)",
                f"{before['resource_count']} → {after['resource_count']}",
                f"{human_bytes(before['used_bytes'])} → {human_bytes(after['used_bytes'])}",
                f"{before['utilization_rate']:.2%} → {after['utilization_rate']:.2%}",
                f"{before['direct_hit_count']} → {after['direct_hit_count']} ({hit['hit_count_delta']:+d})",
                f"{before['hit_rate']:.2%} → {after['hit_rate']:.2%} ({hit['hit_rate_delta']:+.6f})",
            ]
        )
    lines.append(
        _markdown_table(
            ["层级", "资源数量", "占用字节", "利用率", "直接命中次数", "请求占比"],
            rows,
        )
    )
    lines.append("")
    edge = report["edge_hit_summary"]
    lines.append("## 边缘缓存命中率")
    lines.append(
        f"- 边缘直接命中：`{edge['before']['edge_direct_hit_count']}` → "
        f"`{edge['after']['edge_direct_hit_count']}`，差值 "
        f"`{edge['delta']['edge_direct_hit_count_delta']:+d}`"
    )
    lines.append(
        f"- 边缘命中率：`{edge['before']['edge_hit_rate']:.6f}` → "
        f"`{edge['after']['edge_hit_rate']:.6f}`，差值 "
        f"`{edge['delta']['edge_hit_rate_delta']:+.6f}`"
    )
    lines.append(
        f"- 边缘未命中/回源：`{edge['before']['edge_miss_backhaul_count']}` → "
        f"`{edge['after']['edge_miss_backhaul_count']}`，差值 "
        f"`{edge['delta']['edge_miss_backhaul_count_delta']:+d}`"
    )
    lines.append("")

    lines.append("## 热度排序 Top 15")
    heat_rows = []
    for row in report["heat_ranking_top_20"][:15]:
        heat_rows.append(
            [
                row["resource_id"],
                row["access_count"],
                row["last_access_ms"],
                f"{row['heat_score']:.6f}",
                row.get("post_cutoff_access_count", 0),
            ]
        )
    lines.append(_markdown_table(["资源标识", "访问次数", "最近访问时刻", "热度分数", "截止后访问"], heat_rows))
    lines.append("")

    lines.append("## 召回记录")
    if report["recall_records"]:
        recall_rows = []
        for record in report["recall_records"]:
            recall_rows.append(
                [
                    record["recall_priority"],
                    record["resource_id"],
                    record["recall_time_ms"],
                    record["original_tier"],
                    record["target_tier"],
                    f"{record['heat_score']:.6f}",
                ]
            )
        lines.append(
            _markdown_table(
                ["优先级", "资源标识", "召回时刻", "原层级", "迁回目标", "热度分数"],
                recall_rows,
            )
        )
    else:
        lines.append("无符合条件的冷归档召回记录。")
    lines.append("")

    lines.append("## 批次计划执行摘要")
    batch_rows = []
    for batch in report["batch_plan_summary"]:
        batch_rows.append(
            [
                batch["batch_no"],
                batch["direction_label_zh"],
                batch["operation_kind"],
                batch["migration_path"],
                batch["resource_count"],
                human_bytes(batch["total_bytes"]),
                ", ".join(batch["resource_ids"]),
            ]
        )
    lines.append(
        _markdown_table(
            ["批次", "方向", "类型", "路径", "资源数", "字节总量", "资源列表"],
            batch_rows,
        )
    )
    lines.append("")
    lines.append("完整机器可读结果见 `data/output/migration_report.json`，逐项 CSV 见同目录文件。")
    lines.append("")
    return "\n".join(lines)
