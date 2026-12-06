from __future__ import annotations

from pathlib import Path
from typing import Any

from .utils import ensure_dir, write_csv


def _csv_table(rows: list[dict[str, Any]], columns: list[str], limit: int | None = None) -> list[str]:
    if not rows:
        return ["| 无记录 |", "| --- |"]
    shown = rows if limit is None else rows[:limit]
    lines = ["| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]
    for row in shown:
        values = []
        for column in columns:
            value = row.get(column)
            if isinstance(value, (dict, list)):
                value = str(value)
            values.append("" if value is None else str(value).replace("|", "/").replace("\n", " "))
        lines.append("| " + " | ".join(values) + " |")
    if limit is not None and len(rows) > limit:
        lines.append(f"| … 其余 {len(rows) - limit} 行见 CSV/JSON 导出 |")
    return lines


def write_markdown_report(output_dir: str | Path, context: dict[str, Any]) -> Path:
    output = ensure_dir(output_dir)
    path = output / "report.md"
    issues = context.get("issues", [])
    inventory = context.get("inventory", [])
    rhythm = context.get("rhythm_result", {})
    grid = context.get("grid", {})
    timeline = context.get("timeline", [])
    bar_summary = context.get("bar_summary", [])
    assessments = context.get("assessments", [])
    regular_sources = context.get("regular_sources", [])
    acceptance = context.get("acceptance", None)

    selected = rhythm.get("selected_beat_period_s")
    lines: list[str] = []
    lines.append("# 多测点工地声环境规律性调查报告")
    lines.append("")
    lines.append("## 1. 装载与录音清单")
    lines.append("")
    lines.append(f"- 装载错误/警告：{len(issues)} 条；错误级别问题：{sum(1 for item in issues if item.get('severity') == 'error')} 条。")
    lines.append(f"- 已装载测点录音：{len(inventory)} 个；采样率/通道配置在 `loading/recording_inventory.csv` 中逐项列出。")
    if issues:
        lines.append("")
        lines.extend(_csv_table(issues, ["code", "severity", "field_path", "station_id", "message"], limit=20))
    lines.append("")
    lines.append("## 2. 频谱阶梯分类")
    lines.append("")
    lines.append("- 逐帧能量加权质心、低/中/高频能量比重与迟滞防抖标签见 `features/frame_features.csv`。")
    lines.append("- 类别切换候选见 `classification/category_switches.csv`；稳定序列使用中位数平滑、边界迟滞和最短保持帧数。")
    category_counts: dict[str, int] = {}
    for row in context.get("frame_rows", []):
        code = str(row.get("stable_category"))
        category_counts[code] = category_counts.get(code, 0) + 1
    lines.append("- 全测点稳定类别帧计数：" + ", ".join(f"`{code}`={count}" for code, count in sorted(category_counts.items())))
    lines.append("")
    lines.append("## 3. 节拍周期诊断")
    lines.append("")
    lines.append(f"- 选定共享拍间隔：`{selected}` s；候选周期、折算拍数、片内相位一致度和竞争得分见 `rhythm/diagnostic_periods.csv`。")
    dist = rhythm.get("beat_interval_distribution", {})
    lines.append(
        f"- 拍间隔分布：n={dist.get('count')}，中位数={dist.get('median_s')} s，"
        f"P10={dist.get('p10_s')} s，P90={dist.get('p90_s')} s，MAD={dist.get('mad_s')} s。"
    )
    candidates = [
        {
            "candidate_id": row.get("candidate_id"),
            "cycle_period_s": row.get("cycle_period_s"),
            "beat_period_s": row.get("beat_period_s"),
            "phase_consistency_mean": row.get("phase_consistency_mean"),
            "interval_alignment_support": row.get("interval_alignment_support"),
            "score": row.get("score"),
            "selected": row.get("selected"),
        }
        for row in rhythm.get("candidates", [])[:8]
    ]
    lines.append("")
    lines.extend(_csv_table(candidates, ["candidate_id", "cycle_period_s", "beat_period_s", "phase_consistency_mean", "interval_alignment_support", "score", "selected"]))
    lines.append("")
    lines.append("## 4. 共享节拍网格与测点平移")
    lines.append("")
    lines.append(
        f"- 共享拍间隔 `{grid.get('shared_beat_period_s')}` s，每小节 `{grid.get('beats_per_bar')}` 拍，"
        f"小节周期 `{grid.get('bar_period_s')}` s。"
    )
    lines.append(f"- 网格总体 RMS 残差：`{grid.get('grid_residual_rms_s')}` s；逐测点平移与残差见 `grid/station_grid.csv`。")
    station_rows = [
        {
            "station_id": station_id,
            "grid_shift_s": item.get("shift_s"),
            "relative_shift_s": item.get("relative_shift_s"),
            "rms_residual_s": item.get("rms_residual_s"),
            "max_abs_residual_s": item.get("max_abs_residual_s"),
            "quality": item.get("quality"),
            "n_markers": item.get("n_markers"),
        }
        for station_id, item in sorted(grid.get("station_grids", {}).items())
    ]
    lines.append("")
    lines.extend(_csv_table(station_rows, ["station_id", "grid_shift_s", "relative_shift_s", "rms_residual_s", "max_abs_residual_s", "quality", "n_markers"]))
    lines.append("")
    lines.append("## 5. 事件小节时间线")
    lines.append("")
    timeline_rows = [
        {
            "event_id": event["event_id"],
            "start_s": event["start_s"],
            "end_s": event["end_s"],
            "bar_number": event["bar_number"],
            "crossed_bar_numbers": ";".join(map(str, event.get("crossed_bar_numbers", []))),
            "dominant_category": event["dominant_category"],
            "member_station_count": event["station_count"],
            "bar_conflict_stations": ";".join(event.get("bar_conflict_stations", [])),
            "azimuth_deg": (event.get("localization") or {}).get("azimuth_deg"),
            "azimuth_reliable": (event.get("localization") or {}).get("azimuth_reliable"),
        }
        for event in timeline
    ]
    lines.extend(_csv_table(timeline_rows, ["event_id", "start_s", "end_s", "bar_number", "crossed_bar_numbers", "dominant_category", "member_station_count", "bar_conflict_stations", "azimuth_deg", "azimuth_reliable"], limit=40))
    lines.append("")
    lines.append("完整事件、逐测点区间、小节重叠与冲突仲裁见 `events/event_timeline.json` 和 `events/bar_assignments.csv`。")
    lines.append("")
    lines.append("## 6. 方位与可靠性")
    lines.append("")
    pair_count = sum(len((event.get("localization") or {}).get("pair_measurements", [])) for event in timeline)
    reliable_events = sum(1 for event in timeline if (event.get("localization") or {}).get("azimuth_reliable"))
    ambiguous_events = [event["event_id"] for event in timeline if (event.get("localization") or {}).get("periodic_ambiguity")]
    low_snr_events = [event["event_id"] for event in timeline if (event.get("localization") or {}).get("low_snr")]
    lines.append(
        f"- 共计算 {pair_count} 条相邻测点 GCC-PHAT 配对；{reliable_events}/{len(timeline)} 个事件方位标记可靠。"
    )
    lines.append(f"- 低信噪比事件：{', '.join(low_snr_events) if low_snr_events else '无'}。")
    lines.append(f"- 周期时延模糊事件：{', '.join(ambiguous_events) if ambiguous_events else '无'}。")
    lines.append("- 配对时延、SNR、峰比、模糊间隔与 TDOA 定位残差见 `localization/tdoa_pairs.csv`。")
    lines.append("")
    lines.append("## 7. 小节汇总与规律性判定")
    lines.append("")
    bar_nonempty = [row for row in bar_summary if row.get("event_count")]
    lines.append(f"- 有事件小节数：{len(bar_nonempty)}；逐小节类别、方位 circular mean 与质心均值见 `summary/bar_summary.csv`。")
    source_rows = [
        {
            "source_group_id": item["source_group_id"],
            "label": item["label"],
            "regularity_score": item["regularity_score"],
            "event_count": item["event_count"],
            "distinct_bars": len(item["bar_numbers"]),
            "bar_quantization_ratio": item["bar_quantization_ratio"],
            "normalized_interval_cv": item["normalized_start_interval_cv"],
            "phase_consistency_mean": item["phase_consistency_mean"],
            "grid_residual_rms_s": item["grid_residual_rms_s"],
            "azimuth": item.get("azimuth_from_coordinates_deg") or item.get("azimuth_circular_mean_deg"),
        }
        for item in assessments
    ]
    lines.append("")
    lines.extend(_csv_table(source_rows, ["source_group_id", "label", "regularity_score", "event_count", "distinct_bars", "bar_quantization_ratio", "normalized_interval_cv", "phase_consistency_mean", "grid_residual_rms_s", "azimuth"]))
    lines.append("")
    lines.append("### 规律性声源清单与依据")
    for source in regular_sources:
        lines.append(f"- **{source['stable_group_id']}**：评分 {source['regularity_score']}，判定 `regular_construction`。")
        for evidence in source["evidence"]:
            lines.append(f"  - {evidence}")
    if not regular_sources:
        lines.append("- 未达到配置阈值的规律性声源。")
    lines.append("")
    if acceptance is not None:
        lines.append("## 8. 真值验收")
        lines.append("")
        lines.append(f"- 总体结论：{'PASS' if acceptance.get('passed') else 'FAIL'}。")
        check_rows = [
            {"check_id": check.get("check_id"), "name": check.get("name"), "passed": check.get("passed"), "detail": check.get("detail")}
            for check in acceptance.get("checks", [])
        ]
        lines.append("")
        lines.extend(_csv_table(check_rows, ["check_id", "name", "passed", "detail"], limit=30))
        lines.append("")
    lines.append("## 复现命令")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 main.py all")
    lines.append("# 或分步：")
    lines.append("python3 -m acoustic_survey.cli generate --config config/survey_config.json --output data")
    lines.append("python3 -m acoustic_survey.cli run --config config/survey_config.json --data data --output outputs")
    lines.append("python3 -m acoustic_survey.cli verify --config config/survey_config.json --data data --output outputs")
    lines.append("```")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
