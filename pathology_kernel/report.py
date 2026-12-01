"""Human-readable Markdown report rendering for structured kernel outputs."""

from __future__ import annotations

from pathlib import Path

from .io_utils import write_json


def format_seq_ranges(ranges: list[list[int]]) -> str:
    return ";".join(f"{start}" if start == end else f"{start}-{end}" for start, end in ranges)


def _table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(value) for value in row) + " |")
    return "\n".join(lines)


def render_report(result: dict, audit: dict | None = None, incremental: dict | None = None) -> str:
    summary = result["summary"]
    lines: list[str] = []
    lines.append("# 病理切片缓存内核运行报告")
    lines.append("")
    lines.append(f"- 种子：`{result.get('seed')}`")
    lines.append(f"- 源事件记录：{summary['event_record_count']}")
    lines.append(f"- 成功归属事件：{summary['attributed_event_count']}")
    lines.append(f"- 归属缺失/冲突清单：{summary['attribution_issue_count']}")
    lines.append(f"- 标记冲突事件：{summary['marker_conflict_count']}")
    lines.append(
        f"- 回源事件：{summary['origin_event_count']}；回源超时：{summary['origin_timeout_count']}；节点失联：{summary['node_unreachable_count']}"
    )
    lines.append(f"- 守恒检查：{'通过' if result['conservation']['passed'] else '未通过'}")
    lines.append("")

    lines.append("## 热点分片 Top 20")
    top_rows = []
    for item in result["hot_ranking"][:20]:
        windows = ", ".join(
            f"{window['window_start']}~{window['window_end']}({window['access_count']}次,seq {format_seq_ranges(window['source_seq_ranges'])})"
            for window in item["window_evidence"][:3]
        )
        top_rows.append(
            [
                item["rank"],
                item["shard_id"],
                item.get("slice_id"),
                item.get("storage_layer"),
                item.get("size_bytes"),
                item["access_count"],
                item["origin_count"],
                item["origin_ratio_exact"],
                windows,
            ]
        )
    lines.append(
        _table(
            ["排名", "分片", "切片", "存储层", "大小字节", "访问", "回源", "回源比例", "时间窗/序号范围"],
            top_rows,
        )
    )
    lines.append("")

    lines.append("## 归属缺失或冲突清单")
    issue_rows = [
        [
            issue["source_seq"],
            issue["source_file"],
            issue["event_id"],
            issue["shard_id"],
            issue["job_id"],
            issue["issue_type"],
            ", ".join(issue["issue_codes"]),
            issue.get("duplicate_of_source_seq") or "",
        ]
        for issue in result["attribution_issues"]
    ]
    lines.append(_table(["源序号", "文件", "事件", "分片", "作业", "主类型", "全部代码", "重复源序号"], issue_rows))
    lines.append("")

    lines.append("## 缓存节点账目")
    node_rows = []
    for account in result["node_accounts"]:
        node_rows.append(
            [
                account["node_id"],
                account.get("region"),
                account.get("capacity_mbps"),
                account["total_access_count"],
                account["hit_count"],
                account["origin_count"],
                account["distinct_shard_count"],
                account["distinct_job_count"],
            ]
        )
    lines.append(_table(["节点", "区域", "容量Mbps", "访问量", "命中", "回源", "分片数", "作业数"], node_rows))
    lines.append("")

    lines.append("## 失败归因清单")
    failure_rows = []
    for failure in result["failure_classifications"]:
        evidence = failure["evidence"]
        failure_rows.append(
            [
                failure["source_seq"],
                failure["event_id"],
                failure["shard_id"],
                failure["job_id"],
                failure["node_id"],
                failure["failure_time"],
                failure["classification_zh"],
                f"负载 {evidence['node_load_bytes']}/{evidence['node_capacity_bytes']}，过载={evidence['overload']}",
                f"簇大小={evidence['cluster_size']}，邻接={evidence['adjacent_failure_event_ids']}",
            ]
        )
    lines.append(
        _table(
            ["源序号", "事件", "分片", "作业", "节点", "失败时刻", "分类", "负载证据", "邻接证据"],
            failure_rows,
        )
    )
    lines.append("")

    if audit is not None:
        lines.append("## 独立审计")
        lines.append(f"- 结论：{audit['conclusion']}")
        lines.append(
            f"- 逐分片计数一致：{audit['comparison_to_main']['shard_counts_match']}；"
            f"归属链一致：{audit['comparison_to_main']['chain_matches']}；"
            f"节点账目一致：{audit['comparison_to_main']['node_accounts_match']}"
        )
        lines.append("")

    if incremental is not None:
        lines.append("## 局部重算与全量比对")
        for scenario in incremental["scenarios"]:
            comparison = scenario["shard_comparison"]
            lines.append(
                f"- `{scenario['scenario_id']}`：影响 {len(scenario['affected_shard_ids'])} 个分片，"
                f"比对 {comparison['compared_shard_count']} 个分片，"
                f"分歧 {comparison['divergent_shard_count']} 个；"
                f"结果：{'无分歧' if scenario['all_match'] else '存在分歧'}。"
            )
            if comparison["first_divergent_shard_id"]:
                lines.append(
                    f"  - 首个分歧分片：`{comparison['first_divergent_shard_id']}`；"
                    f"字段：`{comparison['first_difference'].get('field')}`。"
                )
        lines.append("")

    lines.append("完整机器可读结果见 `output/analysis.json`、`output/audit.json` 与 `output/incremental_comparison.json`。")
    return "\n".join(lines) + "\n"


def write_report(
    output_dir: str | Path,
    result: dict,
    audit: dict | None = None,
    incremental: dict | None = None,
) -> Path:
    target = Path(output_dir) / "report.md"
    target.write_text(render_report(result, audit, incremental), encoding="utf-8")
    return target
