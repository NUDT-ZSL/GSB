"""Human-readable handoff Markdown report generation."""

from __future__ import annotations
from pathlib import Path
from typing import Any


def _cell(value: Any) -> str:
    text = str(value if value is not None else "")
    return text.replace("|", "\\|").replace("\n", "<br>")


def _metric(metrics: dict[str, Any] | None) -> str:
    if not metrics:
        return "无有效样本"
    return (
        f"时延均值 {metrics.get('mean_latency_ms')} ms；"
        f"丢包率 {metrics.get('loss_rate')}；"
        f"抖动均值 {metrics.get('mean_jitter_ms')} ms"
    )


def write_handoff_markdown(path: str | Path, result: dict[str, Any]) -> Path:
    path = Path(path)
    summary = result.get("summary", {})
    counts = summary.get("counts", {})
    lines: list[str] = []
    lines.append("# 船岸双向链路劣化维护交接报告")
    lines.append("")
    lines.append(f"- 固定种子：`{summary.get('seed', result.get('config', {}).get('seed'))}`")
    lines.append(f"- 接收探针记录：{counts.get('probe_received')}；拒绝记录/周期：{counts.get('rejections')}")
    lines.append(
        f"- 对齐周期：{counts.get('cycles')}，成对周期：{counts.get('paired_cycles')}，"
        f"不成对标记：{counts.get('unpaired_cycles')}，替换重复样本：{counts.get('replaced_samples')}"
    )
    lines.append(
        f"- 窗口：{counts.get('windows')}，劣化窗口：{counts.get('degraded_windows')}，"
        f"劣化区间：{counts.get('intervals')}，维护动作：{counts.get('maintenance_actions')}"
    )
    lines.append("")

    lines.append("## 1. 拒绝清单与统计")
    lines.append("")
    lines.append("| 记录/周期标识 | 阶段 | 业务键 | 周期 | 原因码 | 原因 |")
    lines.append("|---|---|---|---|---|---|")
    for rejection in result["validation"]["rejections"]:
        lines.append(
            "| {record_id} | {stage} | {business_key} | {cycle_id} | {reason_code} | {reason} |".format(
                record_id=_cell(rejection.get("record_id")),
                stage=_cell(rejection.get("stage")),
                business_key=_cell(rejection.get("business_key")),
                cycle_id=_cell(rejection.get("cycle_id")),
                reason_code=_cell(rejection.get("reason_code")),
                reason=_cell(rejection.get("reason")),
            )
        )
    distribution = result["validation"].get("received_distribution", {})
    lines.append("")
    lines.append("接收方向分布：`" + _cell(distribution.get("by_direction")) + "`")
    lines.append("")
    lines.append("接收来源分布：`" + _cell(distribution.get("by_source")) + "`")
    lines.append("")

    lines.append("## 2. 劣化窗口双向指标与分级")
    lines.append("")
    lines.append("| 窗口 | 链路 | 周期范围 | 分级 | 方向 | 跨段/跨配置 | 上行指标 | 下行指标 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for window in result["windows"]:
        if window["grade"] == "normal":
            continue
        cross = []
        if window["cross_segment_window"]:
            cross.append("作业段")
        if window["cross_config_change"]:
            cross.append("阈值配置")
        lines.append(
            "| {window_id} | {link_id} | {start}-{end} | {grade} | {direction} | {cross} | {ul} | {dl} |".format(
                window_id=_cell(window["window_id"]),
                link_id=_cell(window["link_id"]),
                start=window["start_cycle_id"],
                end=window["end_cycle_id"],
                grade=window["grade"],
                direction=window["degradation_direction"],
                cross=_cell("、".join(cross) or "否"),
                ul=_cell(_metric(window["window_metrics"].get("uplink"))),
                dl=_cell(_metric(window["window_metrics"].get("downlink"))),
            )
        )
    lines.append("")

    lines.append("## 3. 劣化区间归因清单")
    lines.append("")
    lines.append("| 区间 | 链路 | 起止周期 | 归因 | 置信度 | 上行评分 | 下行评分 | 持续 | 归因依据 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for interval in result["intervals"]:
        scores = interval["evidence"]["direction_scores"]
        basis = "；".join(interval["attribution_basis"])
        lines.append(
            "| {interval_id} | {link_id} | {start}-{end} | {label} | {confidence} | {su} | {sd} | {duration}周期/{minutes}分钟 | {basis} |".format(
                interval_id=_cell(interval["interval_id"]),
                link_id=_cell(interval["link_id"]),
                start=interval["start_cycle_id"],
                end=interval["end_cycle_id"],
                label=interval["attribution_label"],
                confidence=interval["confidence"],
                su=scores["uplink"],
                sd=scores["downlink"],
                duration=interval["duration_cycles"],
                minutes=interval["duration_minutes"],
                basis=_cell(basis),
            )
        )
    lines.append("")

    lines.append("## 4. 维护决策与优先级")
    lines.append("")
    for action in result["maintenance"]["actions"]:
        lines.append(
            f"### #{action['rank']} {action['action_id']} · {action['link_id']} · {action['priority']}（得分 {action['priority_score']}）"
        )
        lines.append("")
        lines.append(f"- 标题：{action['title']}")
        lines.append(f"- 合并区间：{', '.join(action['merged_interval_ids'])}")
        basis = action["ranking_basis"]
        lines.append(
            "- 评分因子："
            + ", ".join(f"{key}={value}" for key, value in basis["factor_values"].items())
        )
        raw = basis["raw_evidence"]
        lines.append(
            "- 复核依据："
            f"最差分级={raw['worst_grade']}，累计周期={raw['total_duration_cycles']}，"
            f"最大方向评分差={raw['max_direction_score_margin']}，"
            f"同类作业段最大出现次数={raw['max_same_link_segment_occurrence_count']}，"
            f"周期模式={raw['periodic_pattern_expected']}"
        )
        comparison = action.get("ranking_comparison", {})
        if comparison.get("score_gap_to_next") is not None:
            lines.append(f"- 与下一优先级得分差：{comparison['score_gap_to_next']}")
        lines.append("")
        lines.append("可执行任务：")
        for item in action["action_items"]:
            ranges = ", ".join(
                f"{item_range['start_cycle_id']}–{item_range['end_cycle_id']}"
                for item_range in item["affected_cycle_ranges"]
            )
            lines.append(
                f"{item['execution_order']}. `{item['task_id']}` [{item['attribution_label']}] "
                f"{item['recommended_action']}（区间：{', '.join(item['merged_interval_ids'])}；周期：{ranges}）"
            )
        lines.append("")
        lines.append("验证步骤：")
        for step in action["verification_steps"]:
            lines.append(f"- {step}")
        lines.append("")

    lines.append("## 5. 回溯查询")
    lines.append("")
    lines.append("```bash")
    lines.append(
        "python3 main.py query-cycle --db output/run/mooring_link_kernel.sqlite3 "
        "--link MOOR-C03 --cycle C0078"
    )
    lines.append("```")
    lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return path
