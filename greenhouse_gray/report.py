"""Human-readable Markdown verification report rendering."""

from __future__ import annotations

from collections import Counter
from typing import Any


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(cell if cell is not None else "") for cell in row) + " |")
    return "\n".join(lines)


def render_markdown_report(result: dict[str, Any]) -> str:
    summary = result.get("summary", {})
    validation = result.get("validation_report", {})
    routing_config = result.get("config", {}).get("routing", {})
    mirror_config = result.get("config", {}).get("mirror", {})
    batch_config = result.get("config", {}).get("batch", {})
    consistency = result.get("consistency") or {}
    terminal_view = result.get("terminal_view") or {}
    expected = result.get("expected_verification")

    lines: list[str] = []
    lines.append("# 温室灰度路由与镜像核验报告")
    lines.append("")
    lines.append(f"- 运行编号：`{result.get('run_id')}`")
    lines.append(f"- 生成时间：`{result.get('created_at')}`")
    lines.append(f"- 输入目录：`{result.get('input_dir')}`")
    lines.append(f"- 输出目录：`{result.get('output_dir')}`")
    if result.get("seed") is not None:
        lines.append(f"- 确定性种子：`{result.get('seed')}`")
    lines.append(f"- 流水线状态：`{result.get('status')}`")
    lines.append("")

    lines.append("## 1. 总体结论")
    lines.append("")
    lines.append(
        f"- 消息总数：{summary.get('message_total', 0)}；通过字段/时刻校验：{summary.get('validation_passed_count', 0)}；"
        f"最终拒绝：{summary.get('final_rejected_count', 0)}；成功路由：{summary.get('routed_count', 0)}。"
    )
    lines.append(
        f"- 镜像判定复制：{summary.get('mirror_selected_count', 0)} 条；"
        f"镜像批次：{summary.get('batch_count', 0)} 个；批次容量：{batch_config.get('batch_capacity')}。"
    )
    if consistency:
        cs = consistency.get("summary", {})
        lines.append(
            f"- 镜像一致性：{'全部一致' if consistency.get('all_consistent') else '发现不一致'}；"
            f"缺失 {cs.get('missing_message_count', 0)} 条消息，"
            f"重复消息标识 {cs.get('duplicate_message_count', 0)} 个，"
            f"多余回执 {cs.get('unexpected_receipt_message_count', 0)} 个。"
        )
    if expected:
        lines.append(
            f"- 内嵌真值核对：{'PASS' if expected.get('passed') else 'FAIL'}；"
            f"核对消息 {expected.get('checked_message_count')} 条、批次 {expected.get('checked_batch_count')} 个，"
            f"不一致项 {expected.get('mismatch_count', 0)} 个。"
        )
    lines.append("")

    lines.append("## 2. 配置校验")
    lines.append("")
    lines.append(
        f"- 路由配置：{'有效' if routing_config.get('valid') else '无效'}；"
        f"规则数 {len(routing_config.get('rules', []))}；错误 {len(routing_config.get('errors', []))}；"
        f"警告 {len(routing_config.get('warnings', []))}。"
    )
    lines.append(
        f"- 镜像配置：{'有效' if mirror_config.get('valid') else '无效'}；"
        f"规则数 {len(mirror_config.get('rules', []))}；错误 {len(mirror_config.get('errors', []))}。"
    )
    lines.append(f"- 批次配置：{'有效' if batch_config.get('valid') else '无效'}；容量 `{batch_config.get('batch_capacity')}`。")
    config_errors = routing_config.get("errors", []) + mirror_config.get("errors", []) + batch_config.get("errors", [])
    if config_errors:
        lines.append("")
        lines.append(_table(
            ["位置", "代码", "原因"],
            [[error.get("location"), error.get("code"), error.get("message")] for error in config_errors[:50]],
        ))
    lines.append("")

    lines.append("## 3. 消息校验诊断")
    lines.append("")
    message_validation = validation.get("message_validation", {})
    lines.append(
        f"字段完整性与逻辑时刻单调性校验完成：通过 {message_validation.get('accepted_count', 0)} 条，"
        f"校验拒绝 {message_validation.get('rejected_count', 0)} 条；"
        f"路由阶段拒绝 {summary.get('routing_rejected_count', 0)} 条。"
    )
    diagnostics = result.get("diagnostics", [])
    rejected_rows = []
    for diagnostic in diagnostics:
        errors = diagnostic.get("errors", [])
        routing_reject = next(
            (item for item in result.get("routing_decisions", []) if item.get("message_id") == diagnostic.get("message_id") and item.get("status") == "rejected"),
            None,
        )
        if diagnostic.get("status") == "rejected" or routing_reject:
            reasons = "; ".join(error["message"] for error in errors)
            if routing_reject and routing_reject.get("reject_reason"):
                reasons = (reasons + "; " if reasons else "") + routing_reject["reject_reason"]
            rejected_rows.append([
                diagnostic.get("source_index"),
                diagnostic.get("message_id") or "-",
                diagnostic.get("terminal_id") or "-",
                reasons or "未通过后续路由",
            ])
    if rejected_rows:
        lines.append("")
        lines.append(_table(["序号", "消息标识", "终端", "可定位拒绝原因"], rejected_rows[:100]))
    lines.append("")

    lines.append("## 4. 路由决策分布")
    lines.append("")
    decisions = result.get("routing_decisions", [])
    decision_counter = Counter(item.get("route_decision") for item in decisions if item.get("status") == "routed")
    rule_counter = Counter(item.get("rule_id") for item in decisions if item.get("status") == "routed")
    target_counter = Counter(item.get("target_service_id") for item in decisions if item.get("status") == "routed")
    lines.append(_table(
        ["路由结论", "条数"],
        [[key or "-", value] for key, value in decision_counter.most_common()],
    ))
    lines.append("")
    lines.append(_table(
        ["命中规则", "目标服务", "条数"],
        [
            [rule_id, target_id, count]
            for (rule_id, target_id), count in sorted(
                Counter(
                    (item.get("rule_id"), item.get("target_service_id"))
                    for item in decisions
                    if item.get("status") == "routed"
                ).items(),
                key=lambda pair: (str(pair[0][0]), str(pair[0][1])),
            )
        ],
    ))
    lines.append("")

    lines.append("## 5. 镜像批次清单")
    lines.append("")
    batch_reports = {report["batch_no"]: report for report in consistency.get("batch_reports", [])}
    batch_rows = []
    for batch in result.get("batches", []):
        report = batch_reports.get(batch["batch_no"], {})
        first_issue = report.get("first_inconsistent_message_id") or "-"
        batch_rows.append([
            batch["batch_no"],
            batch["batch_code"],
            batch["message_count"],
            batch["first_logical_time"],
            batch["last_logical_time"],
            report.get("status", "-"),
            first_issue,
        ])
    if batch_rows:
        lines.append(_table(
            ["批次序号", "批次编号", "条数", "首逻辑时刻", "末逻辑时刻", "一致性", "首个不一致消息"],
            batch_rows,
        ))
    else:
        lines.append("没有生成镜像批次。")
    lines.append("")

    lines.append("## 6. 一致性核对与首个问题定位")
    lines.append("")
    if consistency:
        issue_rows = []
        for report in consistency.get("batch_reports", []):
            for issue in report.get("issues", []):
                issue_rows.append([
                    issue["batch_no"],
                    issue["message_id"],
                    issue["issue_type"],
                    issue["terminal_id"],
                    issue["firmware_version"],
                    issue["actual_receipt_count"],
                ])
        if issue_rows:
            lines.append(_table(
                ["批次", "消息标识", "类别", "终端", "版本分组", "回执数"],
                issue_rows[:100],
            ))
        else:
            lines.append("所有批次的期望镜像集合与影子回执集合一致，无缺失、无重复。")
        if consistency.get("unexpected_receipts"):
            lines.append("")
            lines.append("额外回执：")
            for item in consistency["unexpected_receipts"][:50]:
                lines.append(f"- `{item['message_id']}`：{item['receipt_count']} 条")
    lines.append("")

    lines.append("## 7. 终端诊断视图")
    lines.append("")
    inconsistent = terminal_view.get("inconsistent_terminals", [])
    if inconsistent:
        lines.append(_table(
            ["终端", "诊断分类", "问题批次", "版本分组", "镜像问题", "路由偏差"],
            [
                [
                    item["terminal_id"],
                    item["classification"],
                    ", ".join(map(str, item["inconsistent_batch_numbers"])) or "-",
                    ", ".join(item["firmware_version_groups"]) or "-",
                    item["issue_count"],
                    item["route_deviation_count"],
                ]
                for item in inconsistent
            ],
        ))
    else:
        lines.append("所有终端的主路路由与镜像批次归属均健康。")
    lines.append("")

    lines.append("## 8. 账目回溯")
    lines.append("")
    lines.append("```bash")
    lines.append(f"python main.py query --ledger {result.get('ledger_path', 'output/default/ledger.sqlite3')} --terminal GH-T-001")
    lines.append(f"python main.py query --ledger {result.get('ledger_path', 'output/default/ledger.sqlite3')} --batch 1")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)
