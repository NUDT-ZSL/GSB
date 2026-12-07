from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .common import write_json, write_jsonl
from .loader import InputBundle


def write_window_csv(path: Path, windows: list[dict[str, Any]]) -> None:
    fields = [
        "window_id",
        "start_at",
        "end_at",
        "config_version",
        "contract_rate",
        "successful_event_count",
        "token_consumed",
        "average_event_rate",
        "average_token_rate",
        "excess_tokens",
        "verdict",
        "cause_event_sequence_nos",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for window in windows:
            row = dict(window)
            row["cause_event_sequence_nos"] = ";".join(
                str(value) for value in window.get("cause_event_sequence_nos", [])
            )
            writer.writerow(row)


def render_summary(
    bundle: InputBundle,
    result: dict[str, Any],
    advice: dict[str, Any],
    output_dir: str | Path | None = None,
) -> str:
    lines: list[str] = []
    lines.append("冷链船岸事件整形运行摘要")
    lines.append("=" * 72)
    lines.append(
        f"输入事件 {result['raw_event_count']} 条；接收有效 "
        f"{result['accepted_total']} 条；拒绝 {result['rejected_total']} 条。"
    )
    lines.append(
        "舱位接收分布: "
        + ", ".join(f"{cabin}={count}" for cabin, count in result["cabin_distribution_received"].items())
    )
    lines.append(
        "有效舱位分布: "
        + ", ".join(f"{cabin}={count}" for cabin, count in result["cabin_distribution_accepted"].items())
    )
    counts = result["counts"]
    lines.append(
        f"终态守恒: 发送 {counts['sent']} / 丢弃 {counts['dropped']} / "
        f"超时补录 {counts['timeout']} / 未决 {counts['unresolved']}；"
        f"守恒={result['conservation_ok']}。"
    )
    lines.append(
        f"令牌消耗合计 {result.get('total_tokens_consumed')}；"
        f"最终桶状态 {result['token_bucket_final']['tokens']} tokens @ "
        f"{result['token_bucket_final']['at']}（{result['token_bucket_final']['config_version']}）。"
    )
    if result["config_changes"]:
        lines.append("配置版本切换:")
        for change in result["config_changes"]:
            lines.append(
                f"  - t={change['at']} {change['old_config_version']} -> "
                f"{change['new_config_version']}，保留令牌 {change['tokens_preserved']}"
            )

    lines.append("")
    lines.append("拒绝清单")
    if bundle.rejections:
        for rejection in bundle.rejections:
            lines.append(
                f"  - {rejection.event_id} seq={rejection.sequence_no} cabin={rejection.cabin_id} "
                f"[{rejection.reason_code}] {rejection.reason}"
            )
    else:
        lines.append("  - 无")

    lines.append("")
    lines.append("滑动窗口核验")
    for window in result["window_accounts"]:
        lines.append(
            f"  - {window['window_id']} [{window['start_at']},{window['end_at']}) "
            f"事件={window['successful_event_count']} 令牌={window['token_consumed']} "
            f"均值={window['average_token_rate']}/s 合同={window['contract_rate']}/s "
            f"判定={window['verdict_label']}"
        )
        if window["verdict"] == "OVER_LIMIT":
            lines.append(
                "      成因序号: " + ",".join(str(seq) for seq in window["cause_event_sequence_nos"])
            )

    lines.append("")
    lines.append("丢弃清单")
    for drop in result["drop_records"]:
        lines.append(
            f"  - {drop['drop_id']} {drop['event_id']} seq={drop['sequence_no']} "
            f"{drop['cabin_id']}/{drop['priority']} @ {drop['dropped_at']} "
            f"{drop['reason_code']} 窗口={drop['window_id']}"
        )
    if not result["drop_records"]:
        lines.append("  - 无")

    lines.append("")
    lines.append("超时人工补录清单")
    for timeout in result["timeout_records"]:
        lines.append(
            f"  - {timeout['timeout_id']} {timeout['event_id']} seq={timeout['sequence_no']} "
            f"{timeout['cabin_id']}/{timeout['priority']} 到期={timeout['deadline_at']} "
            f"实际移出={timeout['actual_dequeue_at']} 超出={timeout['excess_seconds']}s"
        )
    if not result["timeout_records"]:
        lines.append("  - 无")

    lines.append("")
    lines.append("下一次到港建议")
    for recommendation in advice["parameter_recommendations"]:
        lines.append(
            f"  - {recommendation['recommendation_id']} {recommendation['parameter']}: "
            f"{recommendation['current_value']} -> {recommendation['suggested_value']}；"
            f"依据舱位 {','.join(recommendation['evidence_cabin_ids']) or '-'}；"
            f"窗口 {','.join(recommendation['evidence_window_ids']) or '-'}"
        )
    lines.append("")
    lines.append(f"输入目录: {result['input_dir']}")
    if output_dir is not None:
        lines.append(f"产物目录: {Path(output_dir)}")
    return "\n".join(lines) + "\n"


def write_run_outputs(
    output_dir: str | Path,
    bundle: InputBundle,
    result: dict[str, Any],
    advice: dict[str, Any],
) -> dict[str, str]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    write_json(out / "run_report.json", result)
    write_json(
        out / "input_summary.json",
        {
            "input_dir": str(bundle.input_dir),
            "file_hashes": bundle.file_hashes,
            "received_total": bundle.raw_event_count,
            "accepted_total": len(bundle.events),
            "rejected_total": len(bundle.rejections),
            "cabin_distribution_received": bundle.cabin_distribution_received,
            "cabin_distribution_accepted": bundle.cabin_distribution_accepted,
            "priority_distribution_accepted": bundle.priority_distribution_accepted,
            "cabins": [cabin.to_dict() for cabin in bundle.cabins.values()],
            "configs": [config.to_dict() for config in bundle.configs],
        },
    )
    write_json(out / "rejections.json", [item.to_dict() for item in bundle.rejections])
    write_jsonl(out / "event_accounts.jsonl", result["accounts"])
    write_jsonl(out / "token_ledger.jsonl", result["token_ledger"])
    write_jsonl(out / "queue_snapshots.jsonl", result["queue_snapshots"])
    write_jsonl(out / "drop_records.jsonl", result["drop_records"])
    write_jsonl(out / "timeout_records.jsonl", result["timeout_records"])
    write_json(out / "capacity_triggers.json", result["capacity_triggers"])
    write_json(out / "window_accounts.json", result["window_accounts"])
    write_window_csv(out / "window_accounts.csv", result["window_accounts"])
    write_json(
        out / "cabin_priority_statistics.json",
        {
            "by_cabin_priority": advice["group_statistics"],
            "by_cabin": advice["cabin_statistics"],
        },
    )
    write_json(out / "advice_account.json", advice)

    summary = render_summary(bundle, result, advice, out)
    (out / "summary.txt").write_text(summary, encoding="utf-8")

    markdown = ["# 下一次集中到港整形建议账目", ""]
    markdown.append(
        f"- 运行 ID：`{result['run_id']}`；守恒：`{result['conservation_ok']}`；"
        f"峰值队列：`{result['peak_queue_length']}`（入队原始峰值 `{result['peak_raw_queue_length']}`）。"
    )
    markdown.append("")
    markdown.append("## 舱位与优先级统计")
    markdown.append("")
    markdown.append(
        "| 舱位 | 优先级 | 总数 | 发送 | 丢弃率 | 超时率 | 平均排队(s) | 最大排队(s) | 峰值队列 | 依据窗口 |"
    )
    markdown.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for row in advice["group_statistics"]:
        markdown.append(
            f"| {row['cabin_id']} {row['cabin_name']} | {row['priority']} | {row['total_events']} | "
            f"{row['sent_count']} | {row['drop_rate']} | {row['timeout_rate']} | "
            f"{row['average_queue_wait_seconds'] or '-'} | {row['max_queue_wait_seconds']} | "
            f"{row['peak_queue_length']} | {','.join(row['affected_window_ids'])} |"
        )
    markdown.append("")
    markdown.append("## 参数调整建议")
    markdown.append("")
    for rec in advice["parameter_recommendations"]:
        markdown.append(
            f"### {rec['recommendation_id']} `{rec['parameter']}` "
            f"{rec['current_value']} → `{rec['suggested_value']}`"
        )
        markdown.append(f"- 行动：{rec['action']}")
        markdown.append(
            f"- 依据舱位：{', '.join(rec['evidence_cabin_ids']) or '无'}；"
            f"依据窗口：{', '.join(rec['evidence_window_ids']) or '无'}"
        )
        markdown.append(f"- 账目依据：`{rec['basis_statistics']}`")
        markdown.append(f"- 理由：{rec['rationale']}")
        markdown.append("")
    markdown.append("## 越界窗口打散建议")
    markdown.append("")
    if advice["window_spread_recommendations"]:
        for item in advice["window_spread_recommendations"]:
            markdown.append(
                f"- `{item['window_id']}` 均值 {item['observed_average_token_rate']}/s "
                f"vs 合同 {item['contract_rate']}/s，超 {item['excess_tokens']} tokens；"
                f"成因序号 {','.join(map(str, item['cause_sequence_nos']))}；"
                f"建议额外打散 {item['suggested_spread_extra_seconds']}s。"
            )
    else:
        markdown.append("- 所有窗口均未越界。")
    markdown.append("")
    (out / "advice_report.md").write_text("\n".join(markdown), encoding="utf-8")

    return {
        "run_report.json": str(out / "run_report.json"),
        "summary.txt": str(out / "summary.txt"),
        "advice_account.json": str(out / "advice_account.json"),
        "advice_report.md": str(out / "advice_report.md"),
    }
