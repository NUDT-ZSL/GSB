"""Deterministic JSON and Markdown report serialization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_json(path: str | Path, data: dict[str, Any]) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(
        data,
        ensure_ascii=False,
        indent=2,
        sort_keys=False,
        allow_nan=False,
    )
    output_path.write_text(serialized + "\n", encoding="utf-8")
    return output_path


def write_text(path: str | Path, text: str) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(text, encoding="utf-8")
    return output_path


def markdown_escape(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def format_percent(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.2f}%"


def format_number(value: float | int | None, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, int):
        return str(value)
    return f"{value:.{digits}f}"


def render_frequency_markdown(report: dict[str, Any]) -> str:
    theory = report["theory_model"]
    summary = report["summary"]
    lines = [
        "# 抽取频率偏差报告",
        "",
        f"- 固定种子：`{report['seed']}`",
        f"- 保底阈值 N：`{report['threshold']}`",
        f"- 抽取次数：`{report['draws']}`",
        (
            "- 容差口径："
            + (
                "绝对频率偏差"
                if report.get("tolerance_mode") == "absolute_frequency"
                else "相对期望次数偏差"
            )
            + f" ≤ `{report['tolerance']:.2%}`（以含保底修正口径为主）"
        ),
        f"- 事件池 SHA-256：`{report['event_pool_sha256']}`",
        f"- 事件总数：{summary['event_count']}；正权重：{summary['positive_weight_event_count']}；零权重：{summary['zero_weight_event_count']}",
        f"- 实际计数合计：{summary['actual_total_count']}",
        "",
        "## 理论概率口径",
        "",
        f"- 无保底：`{theory['formula_no_pity']}`",
        f"- 含保底修正：`{theory['formula_pity_adjusted']}`",
        f"- 有限视界期望普通（非保底）轮数 A=draws-B：`{theory['expected_normal_draws']:.3f}`",
        f"- 有限视界期望保底触发次数 B：`{theory['expected_forced_draws']:.3f}`",
        f"- 长期稳态保底轮频率：`{theory['long_run_forced_draw_rate']:.4%}`",
        "",
        theory["difference_source"],
        "",
        "## 逐事件偏差",
        "",
        "| 事件ID | 名称 | 稀有度 | 基础权重 | 实际次数 | 实际频率 | 无保底期望 | 无保底相对偏差 | 保底修正期望 | 修正理论频率 | 修正相对偏差 | 容差标记 |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for row in report["events"]:
        no_pity = row["no_pity"]
        pity = row["pity_adjusted"]
        marker = "超出容差" if not pity["within_tolerance"] else "符合容差"
        if pity["tolerance_status"] == "zero_expected_ok":
            marker = "零期望且未出现"
        elif pity["tolerance_status"] == "zero_expected_observed":
            marker = "零期望却出现"
        lines.append(
            "| {event_id} | {name} | {rarity} | {weight} | {count} | {freq} | "
            "{exp0} | {rel0} | {expp} | {probp} | {relp} | {marker} |".format(
                event_id=row["event_id"],
                name=markdown_escape(row["name"]),
                rarity=markdown_escape(row["rarity"]),
                weight=row["base_weight"],
                count=row["actual_count"],
                freq=format_percent(row["actual_frequency"]),
                exp0=format_number(no_pity["expected_count"]),
                rel0=format_percent(no_pity["relative_deviation"]),
                expp=format_number(pity["expected_count"]),
                probp=format_percent(pity["theoretical_probability"]),
                relp=format_percent(pity["relative_deviation"]),
                marker=marker,
            )
        )

    lines.extend(
        [
            "",
            "## 容差结果",
            "",
            f"- 含保底修正口径超出容差的事件：{', '.join(map(str, summary['outside_tolerance_event_ids'])) or '无'}",
            f"- 无保底口径超出同一相对容差的事件：{', '.join(map(str, summary['outside_no_pity_tolerance_event_ids'])) or '无'}",
            f"- 含保底口径最大相对偏差：{format_percent(summary['max_pity_relative_deviation'])}",
            "",
            "## 告警",
            "",
        ]
    )

    if report["warnings"]:
        for warning in report["warnings"]:
            lines.append(f"- `{warning['code']}`：{warning['message']}")
    else:
        lines.append("- 无")

    lines.append("")
    return "\n".join(lines)


def render_compliance_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 保底规则符合性清单",
        "",
        f"- 核验状态：**{report['status'].upper()}**",
        f"- 固定种子：`{report['seed']}`",
        f"- 保底阈值 N：`{report['threshold']}`",
        f"- 核验轮次：{report['total_rounds_checked']}",
        f"- 保底是否启用：{'是' if report['pity_enabled'] else '否（稀有集合为空或无正权重）'}",
        f"- 稀有事件集合：{', '.join(map(str, report['rare_event_ids'])) or '空'}",
        f"- 保底触发次数：{report['trigger_count']}",
        f"- 违规条数：{report['violation_count']}",
        "",
        report["summary"],
        "",
        "## 检查项",
        "",
    ]
    for check in report["checks_performed"]:
        lines.append(f"- `{check}`")

    lines.extend(
        [
            "",
            "## 保底触发记录",
            "",
            "| 轮次 | 抽取前计数器 | 抽取后计数器 | 结果事件ID | 整数随机值 |",
            "|---:|---:|---:|---:|---:|",
        ]
    )
    if report["trigger_records"]:
        for trigger in report["trigger_records"]:
            lines.append(
                f"| {trigger['round']} | {trigger['counter_before']} | "
                f"{trigger['counter_after']} | {trigger['selected_event_id']} | "
                f"{trigger['weighted_random_integer']} |"
            )
    else:
        lines.append("| — | — | — | — | — |")

    lines.extend(
        [
            "",
            "## 违规轮次明细",
            "",
            "| 轮次 | 违规类型 | 当时计数器值 | 详情 |",
            "|---:|---|---:|---|",
        ]
    )
    if report["violations"]:
        for violation in report["violations"]:
            details = violation.get("details", {})
            detail_text = markdown_escape(json.dumps(details, ensure_ascii=False, sort_keys=True))
            lines.append(
                f"| {violation['round']} | `{violation['violation_type']}` | "
                f"{violation['counter_value']} | {detail_text} |"
            )
    else:
        lines.append("| 无 | 无 | 无 | 未发现遗漏触发、错误强制或计数器不一致 |")

    if report["warnings"]:
        lines.extend(["", "## 告警", ""])
        for warning in report["warnings"]:
            lines.append(f"- `{warning['code']}`：{warning['message']}")

    lines.append("")
    return "\n".join(lines)
