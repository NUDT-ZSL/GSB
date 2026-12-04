"""Human-readable and tabular report export."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .analysis import canonical_comparison_payload


def write_json(path: Path | str, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            flat = {}
            for key in fieldnames:
                value = row.get(key, "")
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False, sort_keys=True)
                flat[key] = value
            writer.writerow(flat)


def write_result_files(result: dict[str, Any], out_dir: Path | str) -> dict[str, Path]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    paths["result_json"] = directory / "result.json"
    write_json(paths["result_json"], result)

    paths["slack_order_csv"] = directory / "slack_order.csv"
    _write_csv(
        paths["slack_order_csv"],
        ["order", "request_id", "model_type", "model_version", "arrival", "compute", "deadline", "slack", "memory_required", "preemptible"],
        result["slack_order"],
    )

    paths["diagnostics_csv"] = directory / "diagnostics.csv"
    _write_csv(
        paths["diagnostics_csv"],
        ["request_id", "code", "reasons", "raw_model_type", "arrival", "compute", "deadline", "source_rows"],
        result["diagnostics"],
    )

    paths["feasibility_csv"] = directory / "feasibility_matches.csv"
    _write_csv(
        paths["feasibility_csv"],
        ["request_id", "instance_id", "feasible", "reason", "model_version", "memory_required", "memory_capacity", "compute_capacity", "version_resident", "memory_fits_static_capacity"],
        result["feasibility_matches"],
    )

    paths["no_fit_csv"] = directory / "no_fit.csv"
    _write_csv(
        paths["no_fit_csv"],
        ["request_id", "code", "category", "evidence_code", "evidence", "model_version", "memory_required", "largest_compatible_memory", "candidate_instance_ids"],
        result["no_fit"],
    )

    paths["assignments_csv"] = directory / "assignments.csv"
    _write_csv(
        paths["assignments_csv"],
        ["assignment_id", "request_id", "attempt_no", "instance_id", "model_version", "start_round", "end_round", "remaining_before", "executed_slots", "memory_required", "compute_occupancy", "state", "preemption_id", "recovery_id"],
        result["assignments"],
    )

    curve_rows: list[dict[str, Any]] = []
    for curve in result["occupancy_curve"]:
        for instance_row in curve["instances"]:
            curve_rows.append(
                {
                    "round": curve["round"],
                    "instance_id": instance_row["instance_id"],
                    "memory_used": instance_row["memory_used"],
                    "memory_capacity": instance_row["memory_capacity"],
                    "compute_used": instance_row["compute_used"],
                    "compute_capacity": instance_row["compute_capacity"],
                    "version_groups": instance_row["version_groups"],
                    "active_requests": [item["request_id"] for item in instance_row["active_requests"]],
                }
            )
    paths["occupancy_curve_csv"] = directory / "occupancy_curve.csv"
    _write_csv(
        paths["occupancy_curve_csv"],
        ["round", "instance_id", "memory_used", "memory_capacity", "compute_used", "compute_capacity", "version_groups", "active_requests"],
        curve_rows,
    )

    paths["preemptions_csv"] = directory / "preemptions.csv"
    _write_csv(
        paths["preemptions_csv"],
        ["preemption_id", "request_id", "preemptor_id", "instance_id", "at_round", "remaining_amount", "executed_slots_before_preemption", "victim_priority_key", "preemptor_priority_key", "recovery_id"],
        result["preemptions"],
    )

    paths["recoveries_csv"] = directory / "recoveries.csv"
    _write_csv(
        paths["recoveries_csv"],
        ["recovery_id", "request_id", "preemption_id", "recovery_round", "instance_id", "wait_before_recovery", "remaining_at_recovery", "slack_at_recovery", "delay_candidate"],
        result["recoveries"],
    )

    paths["completions_csv"] = directory / "completions.csv"
    _write_csv(
        paths["completions_csv"],
        ["request_id", "completion_time", "first_start_round", "last_start_round", "final_instance_id", "final_assignment_id", "executed_units", "attempt_count"],
        result["completions"],
    )

    paths["violations_csv"] = directory / "violations.csv"
    _write_csv(
        paths["violations_csv"],
        ["request_id", "category", "reason_code", "completion_time", "overdue_amount", "deadline", "arrival", "compute", "slack", "scheduled", "evidence"],
        result["violations"],
    )

    conservation_rows = result["conservation"]["instance_allocation_balance"]
    paths["conservation_csv"] = directory / "conservation.csv"
    _write_csv(
        paths["conservation_csv"],
        ["instance_id", "curve_compute_slot_units", "assignment_compute_slot_units", "curve_memory_slot_units", "assignment_memory_slot_units", "compute_balanced", "memory_balanced", "memory_peak", "compute_peak", "memory_capacity", "compute_capacity"],
        conservation_rows,
    )

    write_markdown_report(directory / "schedule_report.md", result)
    return paths


def write_markdown_report(path: Path, result: dict[str, Any], checks: list[dict[str, Any]] | None = None) -> None:
    summary = result["summary"]
    lines: list[str] = []
    lines.append("# GPU 检测资料调度复盘报告")
    lines.append("")
    lines.append(f"- 运行状态：`{result['meta']['all_completed']}` / `{result['meta']['stop_reason']}`")
    lines.append(f"- 已提交逻辑轮次：`{result['meta']['committed_rounds']}`")
    lines.append(f"- 请求：原始 {summary['raw_request_count']}，合并后 {summary['merged_request_count']}，有效 {summary['valid_request_count']}")
    lines.append(f"- 诊断 `E_REQ`：{summary['diagnostic_count']}；`E_NOFIT`：{summary['no_fit_count']}")
    lines.append(f"- 完成：{summary['completed_count']}；抢占：{summary['preemption_count']}；恢复：{summary['recovery_count']}")
    lines.append(
        "- 违约归因："
        f"实例不足 {summary['violation_category_counts'].get('INSTANCE_SHORTAGE', 0)}，"
        f"显存不足 {summary['violation_category_counts'].get('MEMORY_SHORTAGE', 0)}，"
        f"抢占延迟 {summary['violation_category_counts'].get('PREEMPTION_DELAY', 0)}"
    )
    lines.append(f"- 工作量守恒：`{result['conservation']['ok']}`；容量向量校验：`{summary['resource_integrity_ok']}`")
    lines.append("")

    lines.append("## 松弛度排序")
    lines.append("")
    lines.append("| # | 请求 | 模型版本 | 到达 | 算力 | 截止 | 松弛 | 显存需求 |")
    lines.append("|---:|---|---|---:|---:|---:|---:|---:|")
    for row in result["slack_order"]:
        lines.append(
            f"| {row['order']} | `{row['request_id']}` | {row['model_version']} | "
            f"{row['arrival']} | {row['compute']} | {row['deadline']} | {row['slack']} | {row['memory_required']} |"
        )
    lines.append("")

    lines.append("## 违约清单与归因")
    lines.append("")
    if not result["violations"]:
        lines.append("无违约请求。")
    else:
        lines.append("| 请求 | 类别 | 完成 | 截止 | 超期 | 证据 |")
        lines.append("|---|---|---:|---:|---:|---|")
        category_names = {
            "INSTANCE_SHORTAGE": "实例不足",
            "MEMORY_SHORTAGE": "显存不足",
            "PREEMPTION_DELAY": "抢占延迟",
        }
        for violation in result["violations"]:
            evidence = violation["evidence"].get("evidence_code", "")
            lines.append(
                f"| `{violation['request_id']}` | {category_names.get(violation['category'], violation['category'])} "
                f"| {violation['completion_time'] if violation['completion_time'] is not None else '未完成'} "
                f"| {violation['deadline']} | {violation['overdue_amount'] if violation['overdue_amount'] is not None else '—'} "
                f"| `{evidence}` |"
            )
    lines.append("")

    lines.append("## 抢占与恢复")
    lines.append("")
    if not result["preemptions"]:
        lines.append("本次运行没有抢占事件。")
    else:
        lines.append("| 被抢占请求 | 挤出者 | 实例 | 时段 | 剩余量 | 恢复轮次 | 等待 | 恢复时松弛 | 候选延迟 |")
        lines.append("|---|---|---|---:|---:|---:|---:|---:|---|")
        recovery_by_preemption = {
            record["preemption_id"]: record for record in result["recoveries"]
        }
        for event in result["preemptions"]:
            recovery = recovery_by_preemption.get(event["preemption_id"])
            if recovery:
                lines.append(
                    f"| `{event['request_id']}` | `{event['preemptor_id']}` | `{event['instance_id']}` "
                    f"| {event['at_round']} | {event['remaining_amount']} | {recovery['recovery_round']} "
                    f"| {recovery['wait_before_recovery']} | {recovery['slack_at_recovery']} "
                    f"| {'是' if recovery['delay_candidate'] else '否'} |"
                )
            else:
                lines.append(
                    f"| `{event['request_id']}` | `{event['preemptor_id']}` | `{event['instance_id']}` "
                    f"| {event['at_round']} | {event['remaining_amount']} | 未恢复 | — | — | — |"
                )
    lines.append("")

    lines.append("## 守恒核对")
    lines.append("")
    lines.append("| 实例 | 曲线算力槽 | 分配算力槽 | 曲线显存槽 | 分配显存槽 | 峰值显存/容量 | 峰值算力/容量 |")
    lines.append("|---|---:|---:|---:|---:|---|---|")
    for row in result["conservation"]["instance_allocation_balance"]:
        lines.append(
            f"| `{row['instance_id']}` | {row['curve_compute_slot_units']} | "
            f"{row['assignment_compute_slot_units']} | {row['curve_memory_slot_units']} | "
            f"{row['assignment_memory_slot_units']} | {row['memory_peak']}/{row['memory_capacity']} | "
            f"{row['compute_peak']}/{row['compute_capacity']} |"
        )
    lines.append("")

    if checks:
        lines.append("## 验收检查")
        lines.append("")
        for check in checks:
            mark = "PASS" if check.get("ok") else "FAIL"
            lines.append(f"- `{mark}` {check.get('name')}: {check.get('detail', '')}")
        lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")


def compare_results(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_payload = canonical_comparison_payload(left)
    right_payload = canonical_comparison_payload(right)
    if left_payload == right_payload:
        return {"ok": True, "differences": []}
    differences: list[dict[str, Any]] = []
    for key in left_payload:
        if left_payload[key] != right_payload[key]:
            differences.append({"section": key})
    return {"ok": False, "differences": differences}
