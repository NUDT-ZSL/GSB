"""Human-readable Markdown and CSV export for kernel runs."""

from __future__ import annotations
import csv
from pathlib import Path
from typing import Any


def export_results_csv(report: dict[str, Any], output_path: str | Path) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "query_id",
        "status",
        "station_id",
        "window_id",
        "window_label",
        "water_level_mean",
        "water_level_count",
        "opening_count",
        "alarm_count",
        "telemetry_row_count",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        for query_id in sorted(report.get("results", {})):
            query_result = report["results"][query_id]
            groups = query_result.get("groups", [])
            if not groups:
                writer.writerow({"query_id": query_id, "status": query_result.get("status", "unknown")})
            for group in groups:
                writer.writerow({**group, "query_id": query_id, "status": query_result.get("status")})


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value)


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 汛期闸站共享扫描内核运行报告")
    lines.append("")
    lines.append(f"- 批次：`{report.get('batch_id')}`")
    config = report.get("config", {})
    lines.append(
        f"- 槽位：`{config.get('slots')}`；重试上限：`{config.get('retry_limit')}`；"
        f"扫描目标行数：`{config.get('scan_target_rows_per_task')}`；"
        f"聚合 bucket 目标行数：`{config.get('agg_target_rows_per_bucket')}`"
    )
    comparison = report.get("comparison")
    if comparison:
        lines.append(
            f"- 基准比对：**{comparison.get('status')}**，"
            f"查询 {comparison.get('compared_queries')} 个、分组 {comparison.get('compared_groups')} 个、"
            f"差异 {comparison.get('difference_count')} 条。"
        )
        if comparison.get("first_difference"):
            first = comparison["first_difference"]
            lines.append(
                f"- 首个不一致：`{first.get('query_id')}` "
                f"`{first.get('station_id')}` / `{first.get('window_id')}` 字段 `{first.get('field')}`"
            )
    invariants = report.get("execution_invariants", {})
    if invariants:
        lines.append(
            f"- 调度峰值槽位：`{invariants.get('observed_peak_slots')}`/"
            f"`{invariants.get('slot_limit')}`；槽位违约 `{len(invariants.get('slot_violations', []))}`；"
            f"调度记录 `{invariants.get('schedule_entry_count')}` 条。"
        )
    trust = report.get("trust", {})
    lines.append(
        f"- 可信查询：{len(trust.get('trusted_query_ids', []))} 个；"
        f"不可信查询：{len(trust.get('untrusted_queries', []))} 个。"
    )
    lines.append("")

    lines.append("## 逐查询分组聚合")
    lines.append("")
    lines.append("| 查询 | 状态 | 闸站 | 时间窗 | 水位均值(m) | 开闸次数 | 告警计数 | 遥测行数 |")
    lines.append("|---|---|---|---|---:|---:|---:|---:|")
    for query_id in sorted(report.get("results", {})):
        query_result = report["results"][query_id]
        status = query_result.get("status", "unknown")
        groups = query_result.get("groups", [])
        if not groups:
            reasons = query_result.get("untrusted_reasons", [])
            reason_text = "; ".join(item.get("reason", "") for item in reasons) if reasons else ""
            lines.append(f"| {query_id} | {status} {reason_text} | - | - | - | - | - | - |")
        for group in groups:
            lines.append(
                "| {qid} | {status} | {station} | {window} | {water} | {opening} | {alarm} | {rows} |".format(
                    qid=query_id,
                    status=status,
                    station=group.get("station_id"),
                    window=group.get("window_id"),
                    water=_fmt(group.get("water_level_mean")),
                    opening=group.get("opening_count"),
                    alarm=group.get("alarm_count"),
                    rows=group.get("telemetry_row_count"),
                )
            )
    lines.append("")

    account = report.get("reuse_account", {})
    if account:
        lines.append("## 复用账目")
        lines.append("")
        lines.append("| 指标 | 值 |")
        lines.append("|---|---:|")
        for key in [
            "query_count",
            "raw_rows_per_independent_query",
            "baseline_scan_rows_total",
            "shared_scan_rows_read",
            "shared_scan_merged_candidate_rows",
            "shared_scan_io_saved_rows",
            "shared_scan_io_reuse_ratio",
            "split_scan_reuse_ratio",
            "predicate_fragment_reuse_ratio",
            "exact_shared_clause_group_count",
            "shared_clause_occurrences",
            "total_clause_occurrences",
            "total_query_routed_rows",
            "candidate_to_routed_fanout_ratio",
        ]:
            lines.append(f"| `{key}` | {_fmt(account.get(key))} |")
        lines.append("")
        lines.append("### 各查询分流行数")
        lines.append("")
        lines.append("| 查询 | 遥测分流 | 开闸分流 | 合计 |")
        lines.append("|---|---:|---:|---:|")
        for query_id in sorted(account.get("query_routed_rows", {})):
            item = account["query_routed_rows"][query_id]
            lines.append(
                f"| {query_id} | {item['telemetry_routed_rows']} | "
                f"{item['opening_routed_rows']} | {item['total_routed_rows']} |"
            )
        lines.append("")

    lines.append("## Stage 与并行度")
    lines.append("")
    lines.append("| Stage | 类型 | 任务数 | 计划并行度 | 槽位并发 | 负载行 | 状态 | 重试任务 | 失败任务 |")
    lines.append("|---|---|---:|---:|---:|---:|---|---:|---:|")
    for stage in report.get("stages", []):
        lines.append(
            "| {sid} | {kind} | {tasks} | {parallel} | {effective} | {load} | {status} | {retried} | {failed} |".format(
                sid=stage.get("stage_id"),
                kind=stage.get("stage_kind"),
                tasks=stage.get("task_count"),
                parallel=stage.get("planned_parallelism"),
                effective=stage.get("effective_slot_parallelism"),
                load=stage.get("load_rows"),
                status=stage.get("status"),
                retried=stage.get("retried_task_count", 0),
                failed=stage.get("failed_task_count", 0),
            )
        )
    lines.append("")

    skew_lines: list[str] = []
    for stage in report.get("stages", []):
        for skew in stage.get("skew_partitions", []) or []:
            skew_lines.append(
                f"- `{skew['partition_id']}`：{skew['row_count']} 行，偏斜比 "
                f"{skew['skew_ratio_vs_median']}x，基数 {skew['station_cardinality']}，"
                f"建议拆分 {skew['recommended_scan_split_count']} 个任务；{skew['rationale']}"
            )
    if skew_lines:
        lines.append("## 偏斜分区拆分依据")
        lines.append("")
        lines.extend(skew_lines)
        lines.append("")

    if report.get("retry_records"):
        lines.append("## 局部重试记录")
        lines.append("")
        lines.append(
            "| 重试 | 原任务 | 次数 | 受影响分区 | 归属查询 | 下游任务 | 状态 | 重试时刻 |"
        )
        lines.append("|---|---|---:|---|---|---|---|---|")
        for record in report["retry_records"]:
            lines.append(
                "| {rid} | `{task}` | {number}/{maxr} | {parts} | {qids} | {down} | {status} | {start}-{end} |".format(
                    rid=record.get("retry_id"),
                    task=record.get("original_task_id"),
                    number=record.get("retry_number"),
                    maxr=record.get("max_retries"),
                    parts=", ".join(record.get("affected_partitions", [])),
                    qids=", ".join(record.get("affected_query_ids", [])),
                    down=", ".join(record.get("downstream_task_ids", [])),
                    status=record.get("retry_status") or record.get("status"),
                    start=record.get("retry_start_logical_time"),
                    end=record.get("retry_end_logical_time"),
                )
            )
        lines.append("")

    if report.get("parse_incidents") or report.get("task_failures") or trust.get("untrusted_queries"):
        lines.append("## 异常与不可信查询")
        lines.append("")
        for incident in report.get("parse_incidents", []):
            lines.append(
                f"- 解析异常 `{incident.get('incident_id')}` `{incident.get('partition_id')}` "
                f"`{incident.get('split_id')}`：{incident.get('reason')}；"
                f"归属查询：{', '.join([])}"
            )
        for failure in report.get("task_failures", []):
            lines.append(
                f"- 任务失败耗尽 `{failure.get('task_id')}`：{failure.get('failure_type')}；"
                f"归属查询：{', '.join(failure.get('affected_query_ids', []))}"
            )
        for item in trust.get("untrusted_queries", []):
            reasons = "; ".join(reason.get("reason", "") for reason in item.get("reasons", []))
            lines.append(f"- 查询 `{item.get('query_id')}` 标记不可信：{reasons}")
        lines.append("")

    lines.append("## 调度序列摘要")
    lines.append("")
    lines.append(
        f"完整 `schedule_sequence` 已写入 JSON；共 {len(report.get('schedule_sequence', []))} 次任务尝试。"
    )
    lines.append("")
    lines.append("| # | Stage | 任务 | 分区/桶 | 尝试 | 槽位 | 开始 | 结束 | 状态 |")
    lines.append("|---:|---|---|---|---:|---:|---:|---:|---|")
    for entry in report.get("schedule_sequence", []):
        target = entry.get("partition_id") or entry.get("split_id") or entry.get("bucket") or "-"
        lines.append(
            "| {seq} | {stage} | `{task}` | {target} | {attempt} | {slots} | {start} | {end} | {status} |".format(
                seq=entry.get("sequence"),
                stage=entry.get("stage_id"),
                task=entry.get("task_id"),
                target=target,
                attempt=entry.get("attempt"),
                slots=entry.get("slots_used"),
                start=entry.get("start_logical_time"),
                end=entry.get("end_logical_time"),
                status=entry.get("status"),
            )
        )
    lines.append("")
    return "\n".join(lines)
