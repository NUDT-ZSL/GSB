"""Before/after parameter comparison for two reproducible runs."""

from __future__ import annotations

from typing import Any

from .reporting import format_percent, markdown_escape


def _event_row_map(bundle: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {
        row["event_id"]: row
        for row in bundle["frequency_report"]["events"]
    }


def build_parameter_comparison(
    base_bundle: dict[str, Any],
    adjusted_bundle: dict[str, Any],
) -> dict[str, Any]:
    base_request = base_bundle["request"]
    adjusted_request = adjusted_bundle["request"]
    base_report = base_bundle["frequency_report"]
    adjusted_report = adjusted_bundle["frequency_report"]
    base_compliance = base_bundle["compliance_report"]
    adjusted_compliance = adjusted_bundle["compliance_report"]
    base_rows = _event_row_map(base_bundle)
    adjusted_rows = _event_row_map(adjusted_bundle)

    ordered_ids: list[int] = []
    for event in base_bundle["events"]:
        ordered_ids.append(event.event_id)
    for event in adjusted_bundle["events"]:
        if event.event_id not in set(ordered_ids):
            ordered_ids.append(event.event_id)

    event_comparison: list[dict[str, Any]] = []
    weight_changed_events: list[dict[str, Any]] = []
    for event_id in ordered_ids:
        base_row = base_rows.get(event_id)
        adjusted_row = adjusted_rows.get(event_id)
        base_weight = base_row["base_weight"] if base_row else None
        adjusted_weight = adjusted_row["base_weight"] if adjusted_row else None
        base_count = base_row["actual_count"] if base_row else None
        adjusted_count = adjusted_row["actual_count"] if adjusted_row else None
        base_freq = base_row["actual_frequency"] if base_row else None
        adjusted_freq = adjusted_row["actual_frequency"] if adjusted_row else None
        base_expected = (
            base_row["pity_adjusted"]["expected_count"] if base_row else None
        )
        adjusted_expected = (
            adjusted_row["pity_adjusted"]["expected_count"] if adjusted_row else None
        )
        name = (
            (base_row or {}).get("name")
            or (adjusted_row or {}).get("name")
            or None
        )
        rarity = (
            (base_row or {}).get("rarity")
            or (adjusted_row or {}).get("rarity")
            or None
        )
        weight_changed = base_weight != adjusted_weight
        if weight_changed:
            weight_changed_events.append(
                {
                    "event_id": event_id,
                    "weight_before": base_weight,
                    "weight_after": adjusted_weight,
                    "weight_delta": (
                        adjusted_weight - base_weight
                        if base_weight is not None and adjusted_weight is not None
                        else None
                    ),
                }
            )

        event_comparison.append(
            {
                "event_id": event_id,
                "name": name,
                "rarity": rarity,
                "weight_before": base_weight,
                "weight_after": adjusted_weight,
                "weight_changed": weight_changed,
                "count_before": base_count,
                "count_after": adjusted_count,
                "count_delta": (
                    adjusted_count - base_count
                    if base_count is not None and adjusted_count is not None
                    else None
                ),
                "frequency_before": base_freq,
                "frequency_after": adjusted_freq,
                "frequency_delta": (
                    adjusted_freq - base_freq
                    if base_freq is not None and adjusted_freq is not None
                    else None
                ),
                "pity_expected_count_before": base_expected,
                "pity_expected_count_after": adjusted_expected,
            }
        )

    base_records = base_bundle["simulation"]["records"]
    adjusted_records = adjusted_bundle["simulation"]["records"]
    comparable_rounds = min(len(base_records), len(adjusted_records))
    first_divergence_round: int | None = None
    first_flag_divergence_round: int | None = None
    divergent_rounds: list[int] = []
    flag_divergent_rounds: list[int] = []

    for index in range(comparable_rounds):
        base_record = base_records[index]
        adjusted_record = adjusted_records[index]
        round_number = int(base_record["round"])
        if base_record["selected_event_id"] != adjusted_record["selected_event_id"]:
            if first_divergence_round is None:
                first_divergence_round = round_number
            divergent_rounds.append(round_number)
        if bool(base_record["forced_by_guarantee"]) != bool(
            adjusted_record["forced_by_guarantee"]
        ):
            if first_flag_divergence_round is None:
                first_flag_divergence_round = round_number
            flag_divergent_rounds.append(round_number)

    threshold_before = int(base_request.threshold)
    threshold_after = int(adjusted_request.threshold)
    events_changed = (
        base_report["event_pool_sha256"] != adjusted_report["event_pool_sha256"]
    )
    threshold_changed = threshold_before != threshold_after

    return {
        "schema_version": "1.0",
        "report_type": "parameter_comparison",
        "comparison_performed": True,
        "same_original_seed": int(base_request.seed) == int(adjusted_request.seed),
        "seed": int(base_request.seed),
        "draws_before": int(base_request.draws),
        "draws_after": int(adjusted_request.draws),
        "scenarios": {
            "before": {
                "label": "调整前",
                "events_path": str(base_request.events_path),
                "event_pool_sha256": base_report["event_pool_sha256"],
                "threshold": threshold_before,
                "output_dir": str(base_bundle["output_dir"]),
                "trigger_count": int(base_compliance["trigger_count"]),
                "violation_count": int(base_compliance["violation_count"]),
            },
            "after": {
                "label": "调整后",
                "events_path": str(adjusted_request.events_path),
                "event_pool_sha256": adjusted_report["event_pool_sha256"],
                "threshold": threshold_after,
                "output_dir": str(adjusted_bundle["output_dir"]),
                "trigger_count": int(adjusted_compliance["trigger_count"]),
                "violation_count": int(adjusted_compliance["violation_count"]),
            },
        },
        "parameter_changes": {
            "threshold_changed": threshold_changed,
            "events_changed": events_changed,
            "weight_changed_event_count": len(weight_changed_events),
            "weight_changes": weight_changed_events,
        },
        "trigger_comparison": {
            "trigger_count_before": int(base_compliance["trigger_count"]),
            "trigger_count_after": int(adjusted_compliance["trigger_count"]),
            "trigger_count_delta": int(adjusted_compliance["trigger_count"])
            - int(base_compliance["trigger_count"]),
            "trigger_rounds_before": base_compliance["trigger_rounds"],
            "trigger_rounds_after": adjusted_compliance["trigger_rounds"],
        },
        "sequence_divergence": {
            "comparable_rounds": comparable_rounds,
            "first_sequence_divergence_round": first_divergence_round,
            "first_policy_flag_divergence_round": first_flag_divergence_round,
            "divergent_round_count": len(divergent_rounds),
            "divergent_rounds": divergent_rounds,
            "policy_flag_divergent_round_count": len(flag_divergent_rounds),
            "policy_flag_divergent_rounds": flag_divergent_rounds,
        },
        "event_frequency_comparison": event_comparison,
        "interpretation": (
            "两次运行分别从同一固定种子初始化独立整数 RNG。权重表变化会改变相同随机整数"
            "到事件区间的映射，因此首次事件结果不同的轮次即为权重/参数影响序列的起点；"
            "之后计数器状态和保底分支也可能继续分叉。阈值变化会直接改变强制条件，"
            "权重变化会改变普通与强制分布。"
        ),
    }


def render_parameter_comparison_markdown(report: dict[str, Any]) -> str:
    if not report.get("comparison_performed"):
        return render_single_run_comparison_markdown(report)

    before = report["scenarios"]["before"]
    after = report["scenarios"]["after"]
    changes = report["parameter_changes"]
    triggers = report["trigger_comparison"]
    divergence = report["sequence_divergence"]
    first_round = divergence["first_sequence_divergence_round"]

    lines = [
        "# 参数调整前后对比报告",
        "",
        f"- 同一原始种子：`{report['seed']}`（`{report['same_original_seed']}`）",
        f"- 抽取次数：调整前 `{report['draws_before']}`；调整后 `{report['draws_after']}`",
        "",
        "## 参数与保底触发",
        "",
        "| 项目 | 调整前 | 调整后 | 变化 |",
        "|---|---:|---:|---:|",
        f"| 事件池 SHA-256 | `{before['event_pool_sha256'][:16]}…` | `{after['event_pool_sha256'][:16]}…` | {'变化' if changes['events_changed'] else '相同'} |",
        f"| 保底阈值 N | {before['threshold']} | {after['threshold']} | {'变化' if changes['threshold_changed'] else '相同'} |",
        f"| 保底触发次数 | {triggers['trigger_count_before']} | {triggers['trigger_count_after']} | {triggers['trigger_count_delta']:+d} |",
        f"| 合规违规数 | {before['violation_count']} | {after['violation_count']} | {after['violation_count'] - before['violation_count']:+d} |",
        "",
        f"- 权重发生变化的事件数：{changes['weight_changed_event_count']}",
        f"- 抽取序列首次分叉轮次：**第 {first_round} 轮**"
        if first_round is not None
        else "- 抽取序列首次分叉轮次：未分叉（两次逐轮结果完全相同）",
        f"- 事件结果分叉轮次数：{divergence['divergent_round_count']} / {divergence['comparable_rounds']}",
        f"- 保底标记首次分叉轮次：第 {divergence['first_policy_flag_divergence_round']} 轮"
        if divergence["first_policy_flag_divergence_round"] is not None
        else "- 保底标记首次分叉轮次：未分叉",
        "",
        "## 逐事件频率对比",
        "",
        "| 事件ID | 名称 | 权重前→后 | 次数前→后 | 频率前 | 频率后 | 频率变化 | 保底修正期望前→后 |",
        "|---:|---|---:|---:|---:|---:|---:|---:|",
    ]

    for row in report["event_frequency_comparison"]:
        weight_text = (
            f"{row['weight_before']} → {row['weight_after']}"
            if row["weight_before"] is not None and row["weight_after"] is not None
            else "—"
        )
        count_text = (
            f"{row['count_before']} → {row['count_after']}"
            if row["count_before"] is not None and row["count_after"] is not None
            else "—"
        )
        expected_text = (
            f"{row['pity_expected_count_before']:.3f} → {row['pity_expected_count_after']:.3f}"
            if row["pity_expected_count_before"] is not None
            and row["pity_expected_count_after"] is not None
            else "—"
        )
        lines.append(
            "| {id} | {name} | {weights} | {counts} | {freq_before} | {freq_after} | {delta} | {expected} |".format(
                id=row["event_id"],
                name=markdown_escape(row["name"]),
                weights=weight_text,
                counts=count_text,
                freq_before=format_percent(row["frequency_before"]),
                freq_after=format_percent(row["frequency_after"]),
                delta=format_percent(row["frequency_delta"]),
                expected=expected_text,
            )
        )

    lines.extend(
        [
            "",
            "## 权重变更明细",
            "",
        ]
    )
    if changes["weight_changes"]:
        lines.append("| 事件ID | 原权重 | 新权重 | 权重差 |")
        lines.append("|---:|---:|---:|---:|")
        for change in changes["weight_changes"]:
            lines.append(
                f"| {change['event_id']} | {change['weight_before']} | "
                f"{change['weight_after']} | {change['weight_delta']:+d} |"
            )
    else:
        lines.append("本次对比没有权重变化。")

    lines.extend(
        [
            "",
            "## 解读",
            "",
            report["interpretation"],
            "",
            f"- 调整前触发轮次：{', '.join(map(str, triggers['trigger_rounds_before'])) or '无'}",
            f"- 调整后触发轮次：{', '.join(map(str, triggers['trigger_rounds_after'])) or '无'}",
            "",
        ]
    )
    return "\n".join(lines)


def build_single_run_comparison_report(bundle: dict[str, Any]) -> dict[str, Any]:
    compliance = bundle["compliance_report"]
    request = bundle["request"]
    return {
        "schema_version": "1.0",
        "report_type": "parameter_comparison",
        "comparison_performed": False,
        "reason": "未提供 --compare-events 或 --compare-threshold，因此只生成当前运行快照。",
        "seed": int(request.seed),
        "threshold": int(request.threshold),
        "draws": int(request.draws),
        "current_run": {
            "events_path": str(request.events_path),
            "event_pool_sha256": bundle["frequency_report"]["event_pool_sha256"],
            "trigger_count": int(compliance["trigger_count"]),
            "violation_count": int(compliance["violation_count"]),
        },
        "how_to_compare": (
            "重新运行同一脚本并追加 --compare-events events_adjusted.json "
            "--compare-threshold 8 --compare-output-dir output/adjusted，"
            "即可生成本报告的调整前后频率对比、触发次数变化和首次分叉轮次。"
        ),
    }


def render_single_run_comparison_markdown(report: dict[str, Any]) -> str:
    current = report["current_run"]
    return "\n".join(
        [
            "# 参数调整前后对比报告",
            "",
            f"- 状态：未执行双运行对比（{report['reason']}）",
            f"- 当前种子：`{report['seed']}`",
            f"- 当前阈值 N：`{report['threshold']}`",
            f"- 当前抽取次数：`{report['draws']}`",
            f"- 当前保底触发次数：{current['trigger_count']}",
            f"- 当前合规违规数：{current['violation_count']}",
            "",
            report["how_to_compare"],
            "",
        ]
    )
