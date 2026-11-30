from __future__ import annotations

import json
from pathlib import Path

from .evaluator import evaluation_to_markdown


def write_json(path: str | Path, payload: dict) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def audit_to_markdown(result: dict) -> str:
    overview = result["overview"]
    lines = [
        "# 轮对检修质量审核报告",
        "",
        "## 总览",
        "",
        f"- 工单数：{overview['work_order_count']}",
        f"- 轮对数：{overview['wheel_count']}",
        f"- 缺陷事件数：{overview['defect_event_count']}",
        f"- 告警数：{overview['warning_count']}",
        f"- 时间冲突数：{overview['conflict_count']}",
        f"- 未识别项数：{overview['unrecognized_count']}",
        f"- 结论：合规 {overview['compliant_wheel_count']}，"
        f"存在风险 {overview['risk_wheel_count']}，"
        f"不合规 {overview['noncompliant_wheel_count']}",
        "",
        "## 轮对结论",
        "",
        "| 轮对 | 缺陷数 | 最高等级 | 时间线节点 | 告警 | 结论 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for wheel in result["wheels"]:
        summary = wheel["summary"]
        lines.append(
            f"| {wheel['wheel_id']} | {summary['defect_event_count']} | "
            f"{summary['max_defect_level'] if summary['max_defect_level'] is not None else '-'} | "
            f"{summary['timeline_length']} | {summary['warning_count']} | "
            f"{summary['conclusion']} |"
        )

    lines.extend(["", "## 告警明细", ""])
    warnings = [
        warning
        for wheel in result["wheels"]
        for warning in wheel["warnings"]
    ]
    if warnings:
        lines.extend(
            [
                "| 告警 | 轮对 | 规则 | 状态对 | 类型 | 依据句 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for warning in warnings:
            evidence = warning["evidence"].replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {warning['warning_id']} | {warning['wheel_id']} | "
                f"{warning['rule_id']} | {warning['source_state']} -> "
                f"{warning['target_state']} | {warning['type']} | {evidence} |"
            )
    else:
        lines.append("无。")

    lines.extend(["", "## 轮对时间线与依据", ""])
    for wheel in result["wheels"]:
        summary = wheel["summary"]
        lines.extend(
            [
                f"### {wheel['wheel_id']}",
                "",
                f"结论：**{summary['conclusion']}**。{summary['conclusion_sentence']}",
                "",
                (
                    f"缺陷类型分布："
                    f"{json.dumps(summary['defect_type_distribution'], ensure_ascii=False)}"
                ),
                "",
            ]
        )
        if wheel["timeline"]:
            for event in wheel["timeline"]:
                time_text = event["time"]["date"] or "时间未知"
                time_note = ""
                if event["time"].get("reason"):
                    time_note = f"（{event['time']['reason']}）"
                lines.append(
                    f"- {time_text} `{event['state']}` "
                    f"{event['description']}；依据：{event['evidence']}{time_note}"
                )
        else:
            lines.append("- 无可构建时间线的事件。")

        for warning in wheel["warnings"]:
            missing = (
                "；缺失环节：" + "、".join(warning["missing_states"])
                if warning["missing_states"]
                else ""
            )
            lines.append(
                f"- 告警 {warning['warning_id']}：{warning['message']}{missing}；"
                f"触发依据：{warning['evidence']}"
            )
        for conflict in wheel["conflicts"]:
            lines.append(
                f"- 时间冲突 `{conflict['type']}`：{conflict['message']}；"
                f"依据：{conflict['evidence']}"
            )
        for item in wheel["unrecognized"]:
            lines.append(
                f"- 未识别项：{item['reason']}；依据：{item['evidence']}"
            )
        lines.append("")

    if result.get("global_unrecognized"):
        lines.extend(["## 全局未识别项", ""])
        for item in result["global_unrecognized"]:
            lines.append(
                f"- {item['work_order_id']}：{item['reason']}；依据：{item['evidence']}"
            )
        lines.append("")
    return "\n".join(lines)


def write_audit_outputs(result: dict, output_dir: str | Path) -> None:
    output_path = Path(output_dir)
    write_json(output_path / "audit_result.json", result)
    output_path.mkdir(parents=True, exist_ok=True)
    (output_path / "audit_summary.md").write_text(
        audit_to_markdown(result),
        encoding="utf-8",
    )


def write_evaluation_outputs(evaluation: dict, output_dir: str | Path) -> None:
    output_path = Path(output_dir)
    payload = {
        key: value
        for key, value in evaluation.items()
        if key != "audit_result"
    }
    write_json(output_path / "evaluation.json", payload)
    write_audit_outputs(evaluation["audit_result"], output_path)
    (output_path / "evaluation_summary.md").write_text(
        evaluation_to_markdown(evaluation) + "\n",
        encoding="utf-8",
    )
