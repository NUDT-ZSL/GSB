"""Read-path cost and merge-ownership diagnostic views."""

from __future__ import annotations
from collections import defaultdict
from typing import Any


def _pct(before: int, after: int) -> float:
    if before <= 0:
        return 0.0
    return round((before - after) / before * 100.0, 2)


def build_diagnostics(
    analysis: dict[str, Any],
    plan: dict[str, Any],
    pruned_view: dict[str, Any],
    comparison: dict[str, Any],
) -> dict[str, Any]:
    cost_rows: list[dict[str, Any]] = []
    for row in comparison["rows"]:
        before_layers = row["baseline"]["layers_visited"]
        after_layers = row["pruned"]["layers_visited"]
        before_blocks = row["baseline"]["blocks_accessed"]
        after_blocks = row["pruned"]["blocks_accessed"]
        cost_rows.append(
            {
                "request_id": row["request_id"],
                "key": row["key"],
                "target": row["target_label"],
                "is_latest": row["target"] == "latest",
                "baseline_layers": before_layers,
                "pruned_layers": after_layers,
                "layers_reduced": before_layers - after_layers,
                "layers_reduction_pct": _pct(before_layers, after_layers),
                "baseline_blocks": before_blocks,
                "pruned_blocks": after_blocks,
                "blocks_reduced": before_blocks - after_blocks,
                "blocks_reduction_pct": _pct(before_blocks, after_blocks),
                "redirect_used": row["pruned"]["redirect_used"],
                "matched": row["matched"],
            }
        )

    # Per-snapshot-version aggregation across channels.
    version_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    latest_rows: list[dict[str, Any]] = []
    for item in cost_rows:
        if item["is_latest"]:
            latest_rows.append(item)
        else:
            version_groups[item["target"]].append(item)

    version_view: list[dict[str, Any]] = []
    for target in sorted(version_groups, key=lambda label: int(label[1:])):
        group = version_groups[target]
        version_view.append(
            {
                "snapshot_version": int(target[1:]),
                "request_count": len(group),
                "baseline_layers_avg": round(sum(r["baseline_layers"] for r in group) / len(group), 2),
                "pruned_layers_avg": round(sum(r["pruned_layers"] for r in group) / len(group), 2),
                "baseline_layers_max": max(r["baseline_layers"] for r in group),
                "pruned_layers_max": max(r["pruned_layers"] for r in group),
                "baseline_blocks_avg": round(sum(r["baseline_blocks"] for r in group) / len(group), 2),
                "pruned_blocks_avg": round(sum(r["pruned_blocks"] for r in group) / len(group), 2),
                "layers_reduction_pct_avg": round(
                    sum(r["layers_reduction_pct"] for r in group) / len(group), 2
                ),
                "blocks_reduction_pct_avg": round(
                    sum(r["blocks_reduction_pct"] for r in group) / len(group), 2
                ),
            }
        )

    # Ownership provenance for the ACTIVE final merged blocks only; the full
    # historical ownership table is persisted in merge_result.json / SQLite.
    active_new_block_ids = {
        entry["block_id"]
        for node in pruned_view["nodes"]
        for entry in node["entries"].values()
    }
    active_ownership = [
        row for row in pruned_view["ownership_table"]
        if row["new_block_id"] in active_new_block_ids
    ]
    source_to_merged: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ownership in active_ownership:
        for source_id in ownership["source_block_ids"]:
            source_to_merged[source_id].append(
                {
                    "new_block_id": ownership["new_block_id"],
                    "op_id": ownership["op_id"],
                    "merged_key": ownership["key"],
                }
            )

    block_origin_view: list[dict[str, Any]] = []
    for bid, rc in sorted(analysis["refcounts"].items(), key=lambda kv: (kv[1]["seq"], kv[0])):
        block_origin_view.append(
            {
                "block_id": bid,
                "key": rc["key"],
                "seq": rc["seq"],
                "value": rc["value"],
                "classification": rc["classification"],
                "live_refs": rc["live_refs"],
                "deleted_refs": rc["deleted_refs"],
                "latest_ref": rc["latest_ref"],
                "refcount": rc["refcount"],
                "referenced_by_live_versions": rc["live_versions"],
                "referenced_by_deleted_versions": rc["deleted_versions"],
                "post_merge_status": pruned_view["block_statuses"].get(bid, "unknown"),
                "merged_into": source_to_merged.get(bid, []),
            }
        )

    reclaimed_blocks = [
        {
            "block_id": tomb["block_id"],
            "key": tomb["key"],
            "seq": tomb["seq"],
            "value": tomb["value"],
            "reason": tomb["reason"],
            "subreason": tomb["subreason"],
            "tombstone_id": tomb["tombstone_id"],
            "op_id": tomb["op_id"],
        }
        for tomb in pruned_view["tombstone_list"]
    ]
    retained_blocks = [
        item for item in block_origin_view
        if item["post_merge_status"] == "active" and item.get("kind", "") != "merged"
    ]
    retained_originals = [
        item for item in block_origin_view
        if item["post_merge_status"] == "active"
    ]

    total_base_layers = sum(r["baseline_layers"] for r in cost_rows)
    total_pruned_layers = sum(r["pruned_layers"] for r in cost_rows)
    total_base_blocks = sum(r["baseline_blocks"] for r in cost_rows)
    total_pruned_blocks = sum(r["pruned_blocks"] for r in cost_rows)
    max_base_depth = max(r["baseline_layers"] for r in cost_rows)
    max_pruned_depth = max(r["pruned_layers"] for r in cost_rows)

    if max_pruned_depth <= 3 and max_base_depth > 10:
        bottleneck = (
            "告警延迟瓶颈主要来自合并不充分：未合并链最深需逐层回溯 "
            f"{max_base_depth} 层，合并后裁剪路径最深仅 {max_pruned_depth} 层；"
            "读路径已通过合并归属/版本重定向完成裁剪，继续合并的边际收益主要在"
            "减少 SQLite 层索引扫描与合并块世代数。"
        )
    elif max_pruned_depth > 3:
        bottleneck = (
            f"裁剪后最深仍需 {max_pruned_depth} 层，说明合并分组仍较碎或读路径"
            "未完全裁剪；应继续执行相邻快照合并并检查路径跳跃计划。"
        )
    else:
        bottleneck = "合并与读路径裁剪均已收敛，读取代价处于低位。"

    return {
        "cost_model": {
            "layers_visited": "读路径实际探测/跨越的链层数（每层一次索引探测）",
            "blocks_accessed": "实际加载的数据块记录数（含为版本边界判定而读取的候选块）",
            "baseline_chain_layers": 1 + len(analysis["initial_nodes"]),
            "pruned_chain_nodes": len(pruned_view["nodes"]),
        },
        "totals": {
            "request_count": len(cost_rows),
            "baseline_layers_total": total_base_layers,
            "pruned_layers_total": total_pruned_layers,
            "layers_reduction_pct": _pct(total_base_layers, total_pruned_layers),
            "baseline_blocks_total": total_base_blocks,
            "pruned_blocks_total": total_pruned_blocks,
            "blocks_reduction_pct": _pct(total_base_blocks, total_pruned_blocks),
            "baseline_max_depth": max_base_depth,
            "pruned_max_depth": max_pruned_depth,
        },
        "latest_request_costs": latest_rows,
        "version_cost_view": version_view,
        "request_costs": cost_rows,
        "ownership_diagnosis": {
            "active_ownership_table": active_ownership,
            "ownership_row_total": len(pruned_view["ownership_table"]),
            "reclaimed_block_count": len(reclaimed_blocks),
            "reclaimed_blocks": reclaimed_blocks,
            "retained_original_block_count": len(retained_originals),
            "retained_original_blocks": retained_originals,
            "block_origin_view": block_origin_view,
        },
        "bottleneck_assessment": bottleneck,
        "merge_plan_summary": {
            "boundary_count": plan["boundary_count"],
            "eligible_before_reclaim": plan["eligible_boundary_count_before_reclaim"],
            "deferred_before_reclaim": plan["deferred_boundary_count_before_reclaim"],
            "reclaim_count": plan["reclamation_plan"]["count"],
        },
    }


def render_markdown(diagnostics: dict[str, Any]) -> str:
    """Render the diagnostic view as an administrator-friendly Markdown report."""
    totals = diagnostics["totals"]
    lines: list[str] = [
        "# 读路径代价与合并归属诊断视图",
        "",
        "## 总览",
        "",
        f"- 读请求总数：{totals['request_count']}",
        f"- 访问层数合计：合并前 {totals['baseline_layers_total']} → "
        f"合并后 {totals['pruned_layers_total']}（降幅 {totals['layers_reduction_pct']}%）",
        f"- 数据块读取合计：合并前 {totals['baseline_blocks_total']} → "
        f"合并后 {totals['pruned_blocks_total']}（降幅 {totals['blocks_reduction_pct']}%）",
        f"- 单请求最深层数：合并前 {totals['baseline_max_depth']} → "
        f"合并后 {totals['pruned_max_depth']}",
        "",
        "## 按快照版本的读取代价（跨通道均值）",
        "",
        "| 快照版本 | 请求数 | 层数前(均) | 层数后(均) | 层数降幅% | "
        "数据块前(均) | 数据块后(均) | 块降幅% |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in diagnostics["version_cost_view"]:
        lines.append(
            f"| v{row['snapshot_version']} | {row['request_count']} | "
            f"{row['baseline_layers_avg']} | {row['pruned_layers_avg']} | "
            f"{row['layers_reduction_pct_avg']} | {row['baseline_blocks_avg']} | "
            f"{row['pruned_blocks_avg']} | {row['blocks_reduction_pct_avg']} |"
        )
    lines += [
        "",
        "## 各通道最新值读取代价",
        "",
        "| 键 | 合并前层数 | 合并后层数 | 层数降幅% | 合并前块数 | 合并后块数 | 块降幅% |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in diagnostics["latest_request_costs"]:
        lines.append(
            f"| {row['key']} | {row['baseline_layers']} | {row['pruned_layers']} | "
            f"{row['layers_reduction_pct']} | {row['baseline_blocks']} | "
            f"{row['pruned_blocks']} | {row['blocks_reduction_pct']} |"
        )
    ownership = diagnostics["ownership_diagnosis"]
    reclaimed = ownership["reclaimed_blocks"]
    reason_counts: dict[str, int] = defaultdict(int)
    for tomb in reclaimed:
        reason_counts[tomb["subreason"]] += 1
    lines += [
        "",
        "## 合并归属与回收来源",
        "",
        f"- 墓碑/零引用回收块：{ownership['reclaimed_block_count']} 个"
        f"（{dict(reason_counts)}）",
        f"- 合并后保留的原始块：{ownership['retained_original_block_count']} 个"
        "（均被存活快照或最新读数引用）",
        f"- 最终活跃合并归属行：{len(ownership['active_ownership_table'])} 条"
        f"（历史归属行共 {ownership['ownership_row_total']} 条，见 merge_result.json）",
        "",
        "| 新块标识 | 通道 | 值 | 来源原块数 | 来源原块 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in ownership["active_ownership_table"]:
        sources = ", ".join(row["source_block_ids"][:8])
        if len(row["source_block_ids"]) > 8:
            sources += f" ...(+{len(row['source_block_ids']) - 8})"
        lines.append(
            f"| {row['new_block_id']} | {row['key']} | {row['value']} | "
            f"{len(row['source_block_ids'])} | {sources} |"
        )
    lines += [
        "",
        "## 瓶颈诊断结论",
        "",
        diagnostics["bottleneck_assessment"],
        "",
        "> 判读：若合并前层数很深而合并后 ≤3 层，说明瓶颈来自合并不充分；"
        "若合并后层数仍高，则应继续执行相邻快照合并并检查读路径裁剪/重定向。",
        "",
    ]
    return "\n".join(lines)
