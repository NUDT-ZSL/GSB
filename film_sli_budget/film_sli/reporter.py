"""ASCII-table console and text report rendering."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any, Iterable


def display_width(text: Any) -> int:
    value = "" if text is None else str(text)
    width = 0
    for char in value:
        width += 2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1
    return width


def pad_cell(text: Any, width: int) -> str:
    value = "" if text is None else str(text)
    return value + " " * max(0, width - display_width(value))


def format_table(headers: list[str], rows: list[list[Any]]) -> str:
    string_rows = [[("" if cell is None else str(cell)) for cell in row] for row in rows]
    widths = [display_width(header) for header in headers]
    for row in string_rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], display_width(cell))

    separator = "+" + "+".join("-" * (width + 2) for width in widths) + "+"
    lines = [separator]
    lines.append(
        "| " + " | ".join(pad_cell(header, widths[index]) for index, header in enumerate(headers)) + " |"
    )
    lines.append(separator)
    for row in string_rows:
        padded = [pad_cell(row[index] if index < len(row) else "", widths[index]) for index in range(len(headers))]
        lines.append("| " + " | ".join(padded) + " |")
    lines.append(separator)
    return "\n".join(lines)


def pct(value: Any, digits: int = 2) -> str:
    if value is None:
        return "N/A"
    return f"{float(value) * 100:.{digits}f}%"


def num(value: Any, digits: int = 2) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def batch_conversion_notes(result: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    contributions_by_batch: dict[str, list[dict[str, Any]]] = {}
    for contribution in result["contributions"]:
        contributions_by_batch.setdefault(contribution["batch_id"], []).append(contribution)

    for batch in result["batches"]:
        parts = contributions_by_batch.get(batch["batch_id"], [])
        part_text = "; ".join(
            (
                f"{part['window_id']}[{part['segment_start']},{part['segment_end']}) "
                f"{part['attributed_frames']}帧/{part['attributed_failed_frames']}失败"
            )
            for part in sorted(parts, key=lambda item: item["window_index"])
        ) or "无窗口交集"
        label = batch.get("frame_type_label") or batch["frame_type"]
        notes.append(
            f"- {batch['batch_id']} | {batch['frame_type']}({label}) | {batch['phase_id']} | "
            f"逻辑区间[{batch['logical_start']},{batch['logical_end']}) | "
            f"总{batch['total_frames']}/成功{batch['success_frames']}/失败{batch['failed_frames']} | "
            f"v{batch.get('record_version', 1)} | 折算: {part_text} | "
            "方法=按帧时间半开区间切分+最大余数法分配失败帧"
        )
    return notes


def render_report(
    dataset: dict[str, Any],
    result: dict[str, Any],
    reconciliation: dict[str, Any] | None = None,
    acceptance: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
    ascii_audit_path: str | Path | None = None,
    rollback_rows: list[dict[str, Any]] | None = None,
    generated_files: dict[str, Path] | None = None,
) -> str:
    lines: list[str] = []
    config = result["config"]
    load_result = result["load_result"]

    lines.append("=" * 100)
    lines.append("FILM REPAIR PIPELINE - SLI WINDOW / ERROR BUDGET / PHASE ADJUDICATION")
    lines.append(f"run_id={result['run_id']}  seed={config.get('seed')}  dataset={dataset.get('dataset_id')}")
    lines.append("runtime=Python standard library only (sqlite3/json/random/dataclasses)")
    if db_path:
        lines.append(f"sqlite_audit={db_path}")
    if ascii_audit_path:
        lines.append(f"ascii_audit_jsonl={ascii_audit_path}")
    if generated_files:
        lines.append("generated_files=" + ", ".join(str(path) for path in generated_files.values()))
    lines.append("=" * 100)

    lines.append("")
    lines.append("1. 批次事件装载、一致性校验与幂等版本")
    lines.append("-" * 100)
    lines.append(
        f"原始批次事件={len(dataset.get('batch_events', []))}；当前有效批次={len(result['batches'])}；"
        f"校验拒绝={len(result['issues'])}；有效阶段事件={len(result['phase_events'])}；"
        f"阶段校验问题={len([i for i in result['issues'] if i.get('event_id')])}"
    )
    if result["issues"]:
        lines.append("")
        lines.append(format_table(
            ["business_code", "batch_id", "event_id", "message"],
            [[issue["business_code"], issue.get("batch_id") or "-", issue.get("event_id") or "-", issue["message"]]
             for issue in result["issues"]],
        ))
    trace_rows = [
        [
            trace.get("source_index"), trace.get("batch_id") or "-",
            "ACCEPT" if trace.get("accepted") else "REJECT",
            trace.get("version") if trace.get("version") is not None else "-",
            trace.get("change_type"), trace.get("business_code") or "-",
        ]
        for trace in result["load_traces"]
    ]
    lines.append("")
    lines.append(format_table(
        ["src", "batch_id", "load", "version", "change", "business_code"], trace_rows
    ))
    lines.append("")
    lines.append(format_table(
        ["batch_id", "frame_type", "phase", "interval", "total", "success", "failed", "v", "windows"],
        [
            [
                batch["batch_id"],
                f"{batch['frame_type']}/{batch.get('frame_type_label') or '-'}",
                batch["phase_id"],
                f"[{batch['logical_start']},{batch['logical_end']})",
                batch["total_frames"], batch["success_frames"], batch["failed_frames"],
                batch.get("record_version", 1),
                len({c["window_id"] for c in result["contributions"] if c["batch_id"] == batch["batch_id"]}),
            ]
            for batch in result["batches"]
        ],
    ))
    lines.append("")
    lines.append("每条事件的可观测帧折算说明：")
    lines.extend(batch_conversion_notes(result))

    lines.append("")
    lines.append("2. 滚动 SLI 窗口与帧时间切分")
    lines.append("-" * 100)
    lines.append(
        f"window_size={config['window_size_frames']} frame_ticks；slide={config['slide_frames']}；"
        f"range=[{config['start_time']},{config['horizon_time']})；"
        "SLI=成功覆盖帧/采样覆盖帧；空窗口 SLI 标记 N/A。"
    )
    lines.append("")
    lines.append(format_table(
        ["window", "boundary", "covered", "failed", "success", "failure_rate", "SLI", "status"],
        [
            [
                row["window_id"], f"[{row['start_time']},{row['end_time']})",
                row["observed_frames"], row["failed_frames"], row["success_frames"],
                pct(row["failure_rate"]), pct(row["sli_value"]), row["status"],
            ]
            for row in result["windows"]
        ],
    ))
    coverage = result["coverage"]
    lines.append("")
    lines.append(
        f"守恒：窗口覆盖总帧={coverage['attributed_total_frames']}，批次总帧={coverage['batch_total_frames']}，"
        f"批次覆盖一致={coverage['batch_coverage_ok']}；相邻窗口核对全部通过={coverage['all_adjacent_ok']}"
    )
    lines.append(format_table(
        ["adjacent pair", "union", "window coverage sum", "batch interval observed", "ok"],
        [
            [
                check["pair"], f"[{check['union_start']},{check['union_end']})",
                check["window_coverage_sum"], check["batch_interval_observed"],
                "YES" if check["ok"] else "NO",
            ]
            for check in coverage["adjacent_checks"]
        ],
    ))

    lines.append("")
    lines.append("3. 错误预算账目与耗尽时刻外推")
    lines.append("-" * 100)
    summary = result["budget_summary"]
    lines.append(
        f"quota={summary['quota_failed_frames']} failed frames；consumed={summary['total_consumed']}；"
        f"remaining={summary['remaining_budget']}；invariant_not_exceeded={summary['invariant_ok']}"
    )
    lines.append(
        f"latest observed window={summary['latest_observed_window_id']} rate={pct(summary['latest_observed_failure_rate'])}；"
        f"current exhaustion_time={num(summary['exhaustion_time'])}；status={summary['projection_status']}"
    )
    lines.append("")
    lines.append(format_table(
        ["window", "end", "deduction", "cumulative", "remaining", "window_rate",
         "ref_window", "extra_frames", "exhaustion_t", "projection_status"],
        [
            [
                entry["window_id"], entry["window_end"], entry["deduction_frames"],
                entry["cumulative_consumed"], entry["remaining_budget"],
                pct(entry["window_failure_rate"]), entry["reference_window_id"] or "-",
                num(entry["projected_additional_frames"]), num(entry["projected_exhaustion_time"]),
                entry["projection_status"],
            ]
            for entry in result["ledger"]
        ],
    ))

    lines.append("")
    lines.append("4. 发布阶段叠加与逐阶段裁决")
    lines.append("-" * 100)
    lines.append(
        f"阈值：rollback>={config['rollback_fail_rate']:.2%}，pause>={config['pause_fail_rate']:.2%}，"
        f"remaining ratio<={config['budget_pause_remaining_ratio']:.2%}；回滚事件无条件优先。"
    )
    lines.append("")
    lines.append(format_table(
        ["segment_id", "phase", "interval", "entry/rollback event", "verdict", "rule",
         "threshold", "trigger W", "peak/latest rate", "remaining"],
        [
            [
                decision["segment_id"],
                decision["phase_id"],
                f"[{decision['segment_start']},{decision['segment_end']})",
                f"{decision['entry_event_id']} / {decision.get('rollback_event_id') or '-'}",
                f"{decision['verdict']}({decision['verdict_label']})",
                decision["rule_code"],
                num(decision["trigger_threshold"], 4) if isinstance(decision["trigger_threshold"], float)
                else decision["trigger_threshold"],
                decision["trigger_window_id"] or "-",
                f"{pct(decision['peak_failure_rate'])} / {pct(decision['latest_failure_rate'])}",
                decision["remaining_budget_at_decision"],
            ]
            for decision in result["phase_decisions"]
        ],
    ))
    for decision in result["phase_decisions"]:
        lines.append("")
        lines.append(
            f"* {decision['segment_id']} phase={decision['phase_id']} => "
            f"{decision['verdict']} / {decision['verdict_label']}；rule={decision['rule_code']}；"
            f"触发阈值={decision['trigger_threshold']}；触发窗口={decision['trigger_window_id'] or '-'}；"
            f"当时剩余预算={decision['remaining_budget_at_decision']}"
        )
        for basis in decision["basis"]:
            lines.append(f"  - [{basis['code']}] {basis['message']}")
        top = decision.get("top_batch") or {}
        if top.get("batch_id"):
            lines.append(
                f"  - 阶段消耗最多批次: {top['batch_id']} / {top.get('frame_type')} "
                f"({top.get('frame_type_label') or '-'}) = {top['consumed_failure_frames']} 失败帧"
            )

    lines.append("")
    lines.append("5. 阶段裁决后的预算再分配")
    lines.append("-" * 100)
    allocation = result["allocation"]
    lines.append(
        f"守恒账目: {allocation['conservation_equation']}；conservation_ok={allocation['conservation_ok']}；"
        f"帧型率单调倾斜={allocation['type_rate_monotonic_ok']}"
    )
    lines.append("")
    lines.append(format_table(
        ["allocation", "batch_id", "frame_type", "remaining_frames", "hist_rate",
         "weight", "raw", "allocated", "budget/frame", "note"],
        [
            [
                row["allocation_id"], row["batch_id"],
                f"{row['frame_type']}/{row.get('frame_type_label') or '-'}",
                row["remaining_unlaunched_frames"], pct(row["historical_failure_rate"]),
                num(row["weight"], 3), num(row["raw_allocation"], 2),
                row["allocated_budget_frames"], num(row["allocation_per_planned_frame"], 5),
                row.get("note") or "-",
            ]
            for row in allocation["rows"]
        ],
    ))
    lines.append("")
    lines.append(format_table(
        ["frame_type", "label", "historical_rate", "allocated_total", "future_batches"],
        [
            [item["frame_type"], item.get("frame_type_label") or "-",
             pct(item["historical_failure_rate"]), item["allocated_budget_frames"],
             item["future_batch_count"]]
            for item in allocation["type_summary"]
        ],
    ))

    if acceptance is not None:
        lines.append("")
        lines.append("6. 人工边界样本与真值验收")
        lines.append("-" * 100)
        for check in acceptance["boundary_checks"]:
            lines.append(
                f"[{'PASS' if check['passed'] else 'FAIL'}] {check['sample_id']} {check['title']} - {check['conclusion']}"
            )
        truth = acceptance["truth_check"]
        lines.append(
            f"[{'PASS' if truth['passed'] else 'FAIL'}] GROUND_TRUTH - {truth['conclusion']} "
            f"(windows={truth['truth_window_count']}, frame_batches={truth['frame_truth_batch_count']})"
        )
        lines.append(f"ACCEPTANCE_OVERALL={'PASS' if acceptance['passed'] else 'FAIL'}")

    lines.append("")
    lines.append("7. 全量重算 vs 逐窗口增量累计")
    lines.append("-" * 100)
    if reconciliation is not None:
        lines.append(
            f"passed={reconciliation['passed']}；compared_windows={reconciliation['compared_windows']}；"
            f"compared_batch_window_rows={reconciliation['compared_batch_window_rows']}；"
            f"diff_count={reconciliation['diff_count']}；material_diff_count={reconciliation['material_diff_count']}；"
            f"phase_order={reconciliation['phase_order_audit']}；"
            f"duplicate_replacements={reconciliation['duplicate_replacement_count_incremental']}"
        )
        lines.append(f"结论：{reconciliation['conclusion']}")
        if reconciliation["diffs"]:
            lines.append("")
            lines.append(format_table(
                ["scope", "window", "batch", "metric", "inc", "full", "diff", "material", "attribution"],
                [
                    [
                        diff["scope"], diff.get("window_id") or "-", diff.get("batch_id") or "-",
                        diff["metric"], diff["incremental_value"], diff["full_value"],
                        diff["difference"], "YES" if diff["material"] else "NO", diff["attribution"],
                    ]
                    for diff in reconciliation["diffs"]
                ],
            ))

    lines.append("")
    lines.append("8. SQLite 审计回看：回滚阶段消耗最多批次与帧型")
    lines.append("-" * 100)
    if rollback_rows:
        lines.append(format_table(
            ["run", "phase", "segment", "rollback_event", "batch", "frame_type",
             "consumed_fail_frames", "attributed_frames"],
            [
                [
                    row["run_id"], row["phase_id"], row["segment_id"],
                    row.get("rollback_event_id") or "-", row["batch_id"],
                    f"{row['frame_type']}/{row.get('frame_type_label') or '-'}",
                    row["consumed_failure_frames"], row["attributed_frames"],
                ]
                for row in rollback_rows
            ],
        ))
    else:
        lines.append("当前运行没有 ROLLBACK 裁决行。")

    lines.append("")
    lines.append("AUDIT_TRAIL_NOTE: SQLite tables store readable UTF-8 JSON and ASCII-escaped payloads;")
    lines.append("the accompanying .ascii.jsonl file contains ensure_ascii=True audit records.")
    lines.append("=" * 100)
    return "\n".join(lines) + "\n"


def write_text_file(path: str | Path, content: str) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    return output


def export_ascii_audit_jsonl(store: Any, path: str | Path) -> Path:
    rows = store.fetch_all("SELECT ascii_payload FROM audit_log ORDER BY run_id, seq, id")
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(row["ascii_payload"] for row in rows) + "\n", encoding="ascii")
    return output


def dump_json(path: str | Path, payload: Any) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output
